"""Unit & rule tests for operations and GPS tracking."""

import asyncio
import json
import os
import time
import uuid
from datetime import date, time as dt_time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException

from app.modules.operations import router as ops_router
from app.modules.operations import service as ops_service
from app.modules.operations.models import (
    Bus,
    BusOwner,
    BusType,
    CheckoutReason,
    DelayReason,
    Driver,
    ReplacementReason,
    RiderState,
    ScanMethod,
    Trip,
    TripDirection,
    TripRider,
    TripStatus,
)
from app.modules.operations.schemas import (
    DelayIn,
    GPSIngestIn,
    ReplacementIn,
    ReturnTimeIn,
    ScanIn,
)
from app.modules.tracking import router as tracking_router
from app.modules.tracking import service as tracking_service
from app.security.gps import GPS_INGEST_PATH, sign_gps_request
from app.security.nonces import ReplayDetected
from app.security.qr import issue_qr_token


def _fake_account(role: str = "driver") -> SimpleNamespace:
    return SimpleNamespace(id=str(uuid.uuid4()), role=role, name="Test User")


def _scalars_result(items: list) -> MagicMock:
    res = MagicMock()
    res.all.return_value = items
    return res


def test_routers_import_and_have_required_routes():
    ops_paths = {r.path for r in ops_router.router.routes}
    tracking_paths = {r.path for r in tracking_router.router.routes}

    for expected in (
        "/lines",
        "/lines/{line_id}",
        "/trips/next",
        "/parent/children/{student_id}/day",
        "/driver/trip/today",
        "/trips/{trip_id}/start",
        "/trips/{trip_id}/end",
        "/trips/{trip_id}/scan",
        "/trips/{trip_id}/delay",
        "/admin/timetable/return-time",
        "/admin/trips/{trip_id}/replacement",
        "/bus-company/fleet",
        "/bus-company/requests",
        "/bus-company/requests/{event_id}",
        "/bus-company/requests/{event_id}/reply",
    ):
        assert expected in ops_paths

    for expected in ("/gps/ingest", "/tracking/me", "/parent/children/{student_id}/tracking"):
        assert expected in tracking_paths


def test_return_time_out_of_range_rejected():
    session = AsyncMock()
    admin = _fake_account("transport_admin")

    for bad_time in ("11:59", "20:01"):
        with pytest.raises(HTTPException) as exc:
            asyncio.run(ops_service.set_return_time(session, admin, ReturnTimeIn(line_ids=[], return_departure_time=bad_time)))
        assert exc.value.status_code == 422
        assert exc.value.detail["code"] == "RETURN_TIME_OUT_OF_RANGE"


def test_end_outbound_trip_marks_waiting_as_absent(monkeypatch):
    driver_user = _fake_account("driver")
    driver_id = uuid.uuid4()
    trip = Trip(
        id=uuid.uuid4(),
        line_id=uuid.uuid4(),
        bus_id=uuid.uuid4(),
        driver_id=driver_id,
        direction=TripDirection.outbound,
        service_date=date.today(),
        status=TripStatus.in_progress,
        departure_time=dt_time(7, 0),
    )
    waiting_rider = TripRider(trip_id=trip.id, student_id=uuid.uuid4(), state=RiderState.waiting)
    boarded_rider = TripRider(trip_id=trip.id, student_id=uuid.uuid4(), state=RiderState.boarded)

    session = AsyncMock()
    session.get.return_value = trip
    session.scalar.return_value = driver_id
    session.scalars.side_effect = [_scalars_result([waiting_rider]), _scalars_result([boarded_rider])]
    monkeypatch.setattr(ops_service, "_trip_out", AsyncMock(return_value={"status": "ended"}))
    notify = AsyncMock()
    monkeypatch.setattr(ops_service, "notify_guardians", notify)

    result = asyncio.run(ops_service.end_trip(session, driver_user, trip.id))
    assert result["status"] == "ended"
    notify.assert_any_await(session, waiting_rider.student_id, "child_absent")
    notify.assert_any_await(session, boarded_rider.student_id, "child_arrived")
    assert trip.status == TripStatus.ended
    assert waiting_rider.state == RiderState.absent
    assert boarded_rider.arrived_at is not None
    session.commit.assert_awaited_once()


def test_scan_enforces_bus_capacity_and_checkout_reason(monkeypatch):
    driver_user = _fake_account("driver")
    driver_id = uuid.uuid4()
    bus = Bus(
        id=uuid.uuid4(),
        plate_number="ABC-123",
        bus_code="B01",
        bus_type=BusType.minibus,
        capacity=1,
        owner=BusOwner.abu_el_hol,
    )
    trip = Trip(
        id=uuid.uuid4(),
        line_id=uuid.uuid4(),
        bus_id=bus.id,
        driver_id=driver_id,
        direction=TripDirection.outbound,
        service_date=date.today(),
        status=TripStatus.in_progress,
        departure_time=dt_time(7, 0),
    )
    student_id = uuid.uuid4()
    rider = TripRider(trip_id=trip.id, student_id=student_id, state=RiderState.waiting)

    session = AsyncMock()
    session.get.side_effect = [trip, bus]
    session.scalar.side_effect = [driver_id, rider]
    monkeypatch.setattr(ops_service, "student_by_identifier", AsyncMock(return_value=student_id))
    monkeypatch.setattr(ops_service, "_counts", AsyncMock(return_value={"boarded": 1, "total": 2}))

    # 1. Bus full -> 409 BUS_CAPACITY_REACHED
    with pytest.raises(HTTPException) as exc:
        asyncio.run(
            ops_service.scan(
                session,
                driver_user,
                trip.id,
                    ScanIn(action="board", method=ScanMethod.manual, qr_token=None, identifier="240100101", reason=None, note=None),
            )
        )
    assert exc.value.status_code == 409
    assert exc.value.detail["code"] == "BUS_CAPACITY_REACHED"

    # 2. Checkout without reason -> 422 REASON_REQUIRED
    session2 = AsyncMock()
    session2.get.return_value = trip
    session2.scalar.return_value = driver_id
    with pytest.raises(HTTPException) as exc2:
        asyncio.run(
            ops_service.scan(
                session2,
                driver_user,
                trip.id,
                    ScanIn(action="checkout", method=ScanMethod.manual, qr_token=None, identifier="240100101", reason=None, note=None),
            )
        )
    assert exc2.value.status_code == 422
    assert exc2.value.detail["code"] == "REASON_REQUIRED"


def test_qr_scan_rejects_replay_and_wrong_line(monkeypatch):
    secret = "test-qr-secret-key-at-least-32-bytes!"
    monkeypatch.setenv("SUTECH_QR_SIGNING_SECRET", secret)

    driver_user = _fake_account("driver")
    driver_id = uuid.uuid4()
    line_id = uuid.uuid4()
    student_id = uuid.uuid4()
    bus = Bus(
        id=uuid.uuid4(),
        plate_number="XYZ-999",
        bus_code="B02",
        bus_type=BusType.coaster,
        capacity=28,
        owner=BusOwner.abu_el_hol,
    )
    trip = Trip(
        id=uuid.uuid4(),
        line_id=line_id,
        bus_id=bus.id,
        driver_id=driver_id,
        direction=TripDirection.outbound,
        service_date=date.today(),
        status=TripStatus.in_progress,
        departure_time=dt_time(7, 0),
    )

    # Wrong line in QR -> 409 NOT_ON_THIS_TRIP
    wrong_token, _ = issue_qr_token(
        subscription_id=str(uuid.uuid4()),
        student_id=str(student_id),
        line_id=str(uuid.uuid4()),
        secret=secret,
    )
    session = AsyncMock()
    session.get.return_value = trip
    session.scalar.return_value = driver_id
    with pytest.raises(HTTPException) as exc:
        asyncio.run(
            ops_service.scan(
                session,
                driver_user,
                trip.id,
                    ScanIn(action="board", method=ScanMethod.qr, qr_token=wrong_token, identifier=None, reason=None, note=None),
            )
        )
    assert exc.value.status_code == 409
    assert exc.value.detail["code"] == "NOT_ON_THIS_TRIP"

    # Replayed jti -> 409 CARD_ALREADY_USED
    valid_token, _ = issue_qr_token(
        subscription_id=str(uuid.uuid4()),
        student_id=str(student_id),
        line_id=str(line_id),
        secret=secret,
    )
    rider = TripRider(trip_id=trip.id, student_id=student_id, state=RiderState.waiting)
    session2 = AsyncMock()
    session2.get.side_effect = [trip, bus]
    session2.scalar.side_effect = [driver_id, rider]
    monkeypatch.setattr(ops_service, "_counts", AsyncMock(return_value={"boarded": 0, "total": 1}))
    monkeypatch.setattr(ops_service, "claim_qr_nonce", AsyncMock(side_effect=ReplayDetected("used")))

    with pytest.raises(HTTPException) as exc2:
        asyncio.run(
            ops_service.scan(
                session2,
                driver_user,
                trip.id,
                    ScanIn(action="board", method=ScanMethod.qr, qr_token=valid_token, identifier=None, reason=None, note=None),
            )
        )
    assert exc2.value.status_code == 409
    assert exc2.value.detail["code"] == "CARD_ALREADY_USED"


def test_delay_rejects_invalid_minutes_and_ended_trip():
    driver_user = _fake_account("driver")
    driver_id = uuid.uuid4()
    trip = Trip(
        id=uuid.uuid4(),
        line_id=uuid.uuid4(),
        bus_id=uuid.uuid4(),
        driver_id=driver_id,
        direction=TripDirection.outbound,
        service_date=date.today(),
        status=TripStatus.ended,
        departure_time=dt_time(7, 0),
    )
    session = AsyncMock()
    session.get.return_value = trip
    session.scalar.return_value = driver_id

    with pytest.raises(HTTPException) as exc:
        asyncio.run(
            ops_service.report_delay(
                session, driver_user, trip.id, DelayIn(minutes=7, reason=DelayReason.traffic, note=None)
            )
        )
    assert exc.value.status_code == 422

    with pytest.raises(HTTPException) as exc2:
        asyncio.run(
            ops_service.report_delay(
                session, driver_user, trip.id, DelayIn(minutes=15, reason=DelayReason.traffic, note=None)
            )
        )
    assert exc2.value.status_code == 409
    assert exc2.value.detail["code"] == "DELAY_OUT_OF_WINDOW"


def test_replacement_preserves_trip_id_and_updates_bus():
    admin = _fake_account("transport_admin")
    old_bus_id = uuid.uuid4()
    new_bus = Bus(
        id=uuid.uuid4(),
        plate_number="SPARE-01",
        bus_code="SP01",
        bus_type=BusType.coaster,
        capacity=28,
        owner=BusOwner.abu_el_hol,
        is_active=True,
    )
    trip = Trip(
        id=uuid.uuid4(),
        line_id=uuid.uuid4(),
        bus_id=old_bus_id,
        driver_id=None,
        direction=TripDirection.outbound,
        service_date=date.today(),
        status=TripStatus.in_progress,
        departure_time=dt_time(7, 0),
    )

    session = AsyncMock()
    session.add = MagicMock()
    session.scalar.side_effect = [trip, None]
    session.get.side_effect = [new_bus, None, new_bus]  # the new bus, the trip's line, the bus again

    res = asyncio.run(
        ops_service.replace_on_trip(
            session,
            admin,
            trip.id,
            ReplacementIn(bus_id=new_bus.id, driver_id=None, reason=ReplacementReason.breakdown, note="Engine issue", sos_id=None),
        )
    )
    assert trip.bus_id == new_bus.id
    assert res["bus"]["plate"] == "SPARE-01"
    session.commit.assert_awaited_once()


def test_gps_ingest_verifies_hmac_and_blocks_replay(monkeypatch):
    device_id = "gps-bus-01"
    secret = "super-secret-gps-device-key-32-bytes!"
    monkeypatch.setenv("SUTECH_GPS_DEVICE_SECRETS", json.dumps({device_id: secret}))

    payload = GPSIngestIn(lat=30.0444, lng=31.2357, speed_kmh=42.5)
    raw_body = payload.model_dump_json().encode("utf-8")
    ts = str(int(time.time()))
    nonce = "nonce_1234567890abcdef"
    sig = sign_gps_request(
        device_id=device_id,
        secret=secret,
        method="POST",
        path=GPS_INGEST_PATH,
        timestamp=ts,
        nonce=nonce,
        body=raw_body,
    )

    bus = Bus(
        id=uuid.uuid4(),
        plate_number="GPS-101",
        bus_code="G01",
        gps_device_id=device_id,
        bus_type=BusType.coaster,
        capacity=28,
        owner=BusOwner.abu_el_hol,
        is_active=True,
    )

    # Valid GPS request
    session = AsyncMock()
    session.scalar.side_effect = [bus, None]
    session.get.return_value = None
    monkeypatch.setattr(tracking_service, "claim_gps_nonce", AsyncMock(return_value=None))

    out = asyncio.run(
        tracking_service.ingest_gps_fix(
            session,
            device_id=device_id,
            timestamp=ts,
            nonce=nonce,
            signature=sig,
            method="POST",
            path=GPS_INGEST_PATH,
            raw_body=raw_body,
            payload=payload,
        )
    )
    assert out["ok"] is True
    session.commit.assert_awaited_once()

    # Replayed nonce -> 409 GPS_REPLAY_DETECTED
    session2 = AsyncMock()
    session2.scalar.side_effect = [bus, None]
    monkeypatch.setattr(tracking_service, "claim_gps_nonce", AsyncMock(side_effect=ReplayDetected("replay")))
    with pytest.raises(HTTPException) as exc:
        asyncio.run(
            tracking_service.ingest_gps_fix(
                session2,
                device_id=device_id,
                timestamp=ts,
                nonce=nonce,
                signature=sig,
                method="POST",
                path=GPS_INGEST_PATH,
                raw_body=raw_body,
                payload=payload,
            )
        )
    assert exc.value.status_code == 409
    assert exc.value.detail["code"] == "GPS_REPLAY_DETECTED"


def test_not_going_is_sent_to_every_guardian_as_a_notification(monkeypatch):
    student, g1, g2 = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    added = []

    class Rows:
        def scalars(self):
            return self

        def all(self):
            return [str(g1), str(g2)]

    session = AsyncMock()
    session.execute.return_value = Rows()
    session.add = added.append
    monkeypatch.setattr(ops_service, "student_display", AsyncMock(return_value=("Ahmed", "240102791")))

    asyncio.run(ops_service.notify_guardians(session, student, "child_not_going", date(2027, 1, 3)))
    assert [n.account_id for n in added] == [str(g1), str(g2)]
    assert all(n.kind == "child_not_going" and n.link_target == "child_day" for n in added)
    assert "03/01/2027" in added[0].body and "Ahmed" in added[0].body
