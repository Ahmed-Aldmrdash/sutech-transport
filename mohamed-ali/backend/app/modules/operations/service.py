"""Async business logic for operations (lines, trips, attendance, absences, bus company)."""

import logging
import os
import uuid
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Awaitable, Callable, Optional
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from fastapi.encoders import jsonable_encoder
from sqlalchemy import bindparam, func, or_, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.modules.auth.models import Account
from app.modules.operations.models import (
    Absence,
    AbsenceStatus,
    Bus,
    BusEventRequest,
    BusLivePosition,
    Driver,
    EventRequestStatus,
    Line,
    LineAssignment,
    OpsIdempotencyKey,
    RiderState,
    ScanMethod,
    Stop,
    Trip,
    TripDelay,
    TripDirection,
    TripReplacement,
    TripRider,
    TripStatus,
    cairo_today,
    utcnow,
)
from app.modules.operations.schemas import (
    AbsenceIn,
    AssignmentIn,
    BusCompanyReplyIn,
    BusIn,
    BusUpdate,
    DelayIn,
    DriverIn,
    DriverUpdate,
    LineCreate,
    LineUpdate,
    ReplacementIn,
    ReturnTimeIn,
    ScanIn,
    StopIn,
)
from app.security.nonces import ReplayDetected, claim_qr_nonce
from app.security.qr import QRTokenError, verify_qr_token

log = logging.getLogger(__name__)

CAIRO = ZoneInfo("Africa/Cairo")
UTC = timezone.utc

SERVICE_WEEKDAYS = {6, 0, 1, 2, 3}  # Sun-Thu
DEFAULT_RETURN_TIME = time(16, 30)
RETURN_TIME_MIN, RETURN_TIME_MAX = time(12, 0), time(20, 0)
FALLBACK_FIRST_PICKUP = time(7, 0)
ABSENCE_HORIZON_DAYS = 7
DELAY_WINDOW = timedelta(minutes=60)
ALLOWED_DELAY_MINUTES = {5, 10, 15, 20, 30, 45, 60}
SEATS_BY_BUS_TYPE = {"minibus": 14, "coaster": 28, "midibus": 33, "large_bus": 50}

CREW_ROLES = ("driver", "supervisor")
OFFICE_ROLES = ("transport_admin", "super_admin")


def as_uuid(val: uuid.UUID | str) -> uuid.UUID:
    return val if isinstance(val, uuid.UUID) else uuid.UUID(str(val))


def at_cairo(d: date, t: time) -> datetime:
    return datetime.combine(d, t, tzinfo=CAIRO).astimezone(UTC)


def is_service_day(d: date) -> bool:
    return d.weekday() in SERVICE_WEEKDAYS


def hhmm(t: Optional[time]) -> Optional[str]:
    return t.strftime("%H:%M") if t else None


def pick_lang(lang: str, ar: Optional[str], en: Optional[str]) -> Optional[str]:
    return (en or ar) if lang == "en" else (ar or en)


def err(status: int, code: str, message: str = "") -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "message": message or code})


def get_qr_secret() -> str:
    return os.getenv("SUTECH_QR_SIGNING_SECRET") or os.getenv("QR_SIGNING_SECRET") or ("dev-qr-secret-key-32-bytes-long!")


def emit_event(event_type: str, payload: dict[str, Any]) -> None:
    log.info("event %s %s", event_type, payload)


def record_audit(actor_id: uuid.UUID, action: str, area: str, target: str, detail: str = "") -> None:
    log.info("audit actor=%s action=%s area=%s target=%s detail=%s", actor_id, action, area, target, detail)


async def run_idempotent(
    session: AsyncSession,
    user_id: uuid.UUID,
    key: Optional[str],
    endpoint: str,
    fn: Callable[[], Awaitable[dict[str, Any]]],
) -> dict[str, Any]:
    if not key:
        return await fn()
    q = select(OpsIdempotencyKey).where(
        OpsIdempotencyKey.user_id == user_id,
        OpsIdempotencyKey.key == key,
        OpsIdempotencyKey.endpoint == endpoint,
    )
    found = await session.scalar(q)
    if found:
        return found.response_body
    result = jsonable_encoder(await fn())
    try:
        session.add(OpsIdempotencyKey(user_id=user_id, key=key, endpoint=endpoint, response_body=result))
        await session.commit()
    except IntegrityError:
        await session.rollback()
        found = await session.scalar(q)
        if found:
            return found.response_body
    return result


# ---- Cross-module helpers (subscriptions, accounts, SOS) ----
async def seats_used_by_line(session: AsyncSession, line_ids: list[uuid.UUID]) -> dict[uuid.UUID, int]:
    if not line_ids:
        return {}
    stmt = text(
        "SELECT line_id, count(*) AS n FROM subscriptions "
        "WHERE status IN ('reserved','payment_review','active') AND line_id IN :ids "
        "GROUP BY line_id"
    ).bindparams(bindparam("ids", expanding=True))
    rows = (await session.execute(stmt, {"ids": line_ids})).all()
    return {as_uuid(r.line_id): int(r.n) for r in rows}


async def get_line_seat_summary(session: AsyncSession, line_id: uuid.UUID) -> dict[str, int]:
    """Shared helper for Ahmed Shafiq's subscriptions module."""
    line = await _get_line(session, line_id)
    used = (await seats_used_by_line(session, [line.id])).get(line.id, 0)
    return {
        "total_seats": line.total_seats,
        "used_seats": used,
        "available_seats": max(line.total_seats - used, 0),
    }


async def student_active_line_id(session: AsyncSession, student_id: uuid.UUID) -> Optional[uuid.UUID]:
    val = await session.scalar(
        text(
            "SELECT line_id FROM subscriptions WHERE student_id = :s AND status = 'active' "
            "ORDER BY activated_at DESC NULLS LAST LIMIT 1"
        ),
        {"s": student_id},
    )
    return as_uuid(val) if val else None


async def active_subscribers(session: AsyncSession, line_id: uuid.UUID) -> list[Any]:
    res = await session.execute(
        text("SELECT student_id, stop_id, activated_at FROM subscriptions WHERE line_id = :l AND status = 'active'"),
        {"l": line_id},
    )
    return list(res.all())


async def user_is_subscriber_of_line(session: AsyncSession, user_id: uuid.UUID, line_id: uuid.UUID) -> bool:
    val = await session.scalar(
        text("SELECT 1 FROM subscriptions WHERE student_id = :u AND line_id = :l AND status = 'active' LIMIT 1"),
        {"u": user_id, "l": line_id},
    )
    return bool(val)


async def student_by_identifier(session: AsyncSession, identifier: str) -> Optional[uuid.UUID]:
    acc = await session.scalar(select(Account).where(Account.identifier == identifier.strip()).limit(1))
    return as_uuid(acc.id) if acc else None


async def student_display(session: AsyncSession, student_id: uuid.UUID) -> tuple[str, str]:
    acc = await session.scalar(select(Account).where(Account.id == str(student_id)).limit(1))
    return (acc.name, acc.identifier) if acc else ("", "")


async def has_open_sos(session: AsyncSession, trip_id: uuid.UUID) -> bool:
    val = await session.scalar(
        text("SELECT 1 FROM sos_reports WHERE trip_id = :t AND status <> 'closed' LIMIT 1"),
        {"t": str(trip_id)},
    )
    return bool(val)


# ---- Lines ----
def first_pickup_time(line: Line) -> Optional[time]:
    times = [s.pickup_time for s in line.stops if s.pickup_time]
    return min(times) if times else None


def line_to_out(line: Line, lang: str, used: int) -> dict[str, Any]:
    return {
        "id": str(line.id),
        "code": line.code,
        "name": pick_lang(lang, line.ar_name, line.en_name),
        "ar_name": line.ar_name,
        "en_name": line.en_name,
        "price_piasters": line.price_piasters,
        "bus_type": line.bus_type.value if line.bus_type else None,
        "total_seats": line.total_seats,
        "available_seats": max(line.total_seats - used, 0),
        "first_pickup_time": hhmm(first_pickup_time(line)),
        "arrival_campus": {"from": hhmm(line.arrival_campus_from), "to": hhmm(line.arrival_campus_to)},
        "time_departure_return": hhmm(line.return_departure_time or DEFAULT_RETURN_TIME),
        "stops": [
            {
                "id": str(s.id),
                "name": pick_lang(lang, s.ar_name, s.en_name),
                "ar_name": s.ar_name,
                "en_name": s.en_name,
                "order": s.stop_order,
                "pickup_time": hhmm(s.pickup_time),
                "location": {"lat": s.lat, "lng": s.lng} if s.lat is not None and s.lng is not None else None,
                "note": s.note,
            }
            for s in line.stops
        ],
    }


async def _get_line(session: AsyncSession, line_id: uuid.UUID) -> Line:
    line = await session.scalar(select(Line).options(selectinload(Line.stops)).where(Line.id == line_id))
    if not line:
        raise err(404, "LINE_NOT_FOUND", "Line not found")
    return line


async def list_lines(session: AsyncSession, lang: str) -> list[dict[str, Any]]:
    lines = (
        await session.scalars(select(Line).options(selectinload(Line.stops)).where(Line.is_active.is_(True)).order_by(Line.code))
    ).all()
    used = await seats_used_by_line(session, [l.id for l in lines])
    return [line_to_out(l, lang, used.get(l.id, 0)) for l in lines]


async def line_detail(session: AsyncSession, user: Account, line_id: uuid.UUID, lang: str) -> dict[str, Any]:
    line = await _get_line(session, line_id)
    used = (await seats_used_by_line(session, [line.id])).get(line.id, 0)
    out = line_to_out(line, lang, used)
    a = await session.scalar(
        select(LineAssignment).where(LineAssignment.line_id == line.id, LineAssignment.is_active.is_(True)).limit(1)
    )
    bus_out = None
    if a:
        b = await session.get(Bus, a.bus_id)
        d = await session.get(Driver, a.driver_id) if a.driver_id else None
        show_phone = user.role in OFFICE_ROLES + CREW_ROLES or await user_is_subscriber_of_line(
            session, as_uuid(user.id), line.id
        )
        bus_out = {
            "bus_type": b.bus_type.value if b else None,
            "plate": b.plate_number if b else None,
            "driver": {"name": d.full_name, "phone": d.phone_number if show_phone else None} if d else None,
        }
    out["bus"] = bus_out
    return out


# ---- Trips & Crew ----
async def _build_roster(session: AsyncSession, trip: Trip) -> None:
    dep_utc = at_cairo(trip.service_date, trip.departure_time)
    stops = {s.id for s in (await session.scalars(select(Stop).where(Stop.line_id == trip.line_id))).all()}
    absences = (
        await session.scalars(
            select(Absence).where(Absence.service_date == trip.service_date, Absence.status == AbsenceStatus.active)
        )
    ).all()
    away = {a.student_id: a for a in absences}
    for r in await active_subscribers(session, trip.line_id):
        if r.activated_at and r.activated_at >= dep_utc:
            continue
        sid = as_uuid(r.student_id)
        ab = away.get(sid)
        session.add(
            TripRider(
                trip_id=trip.id,
                student_id=sid,
                stop_id=as_uuid(r.stop_id) if r.stop_id and as_uuid(r.stop_id) in stops else None,
                state=RiderState.not_going if ab else RiderState.waiting,
                going_not_reason=ab.reason if ab else None,
            )
        )


async def ensure_trips_for_date(session: AsyncSession, service_date: date) -> None:
    if not is_service_day(service_date):
        return
    assignments = (
        await session.scalars(
            select(LineAssignment).where(
                LineAssignment.is_active.is_(True),
                LineAssignment.starts_on <= service_date,
                or_(LineAssignment.ends_on.is_(None), LineAssignment.ends_on >= service_date),
            )
        )
    ).all()
    for a in assignments:
        line = await session.scalar(select(Line).options(selectinload(Line.stops)).where(Line.id == a.line_id))
        if not line or not line.is_active:
            continue
        for direction, dep in (
            (TripDirection.outbound, first_pickup_time(line) or FALLBACK_FIRST_PICKUP),
            (TripDirection.return_trip, line.return_departure_time or DEFAULT_RETURN_TIME),
        ):
            exists = await session.scalar(
                select(Trip.id).where(
                    Trip.line_id == a.line_id,
                    Trip.bus_id == a.bus_id,
                    Trip.direction == direction,
                    Trip.service_date == service_date,
                )
            )
            if exists:
                continue
            trip = Trip(
                line_id=a.line_id,
                bus_id=a.bus_id,
                driver_id=a.driver_id,
                supervisor_user_id=a.supervisor_user_id,
                direction=direction,
                service_date=service_date,
                departure_time=dep,
            )
            session.add(trip)
            await session.flush()
            await _build_roster(session, trip)
    await session.commit()


async def _trip_or_404(session: AsyncSession, trip_id: uuid.UUID) -> Trip:
    trip = await session.get(Trip, trip_id)
    if not trip:
        raise err(404, "NOT_FOUND", "Trip not found")
    return trip


async def _assert_crew_of_trip(session: AsyncSession, user: Account, trip: Trip) -> None:
    uid = as_uuid(user.id)
    me_driver = await session.scalar(select(Driver.id).where(Driver.user_id == uid))
    if user.role == "driver" and me_driver and me_driver == trip.driver_id:
        return
    if user.role == "supervisor" and trip.supervisor_user_id == uid:
        return
    if user.role == "driver" and me_driver:
        relieved = await session.scalar(
            select(TripReplacement.id).where(
                TripReplacement.trip_id == trip.id, TripReplacement.old_driver_id == me_driver
            )
        )
        if relieved:
            raise err(403, "DRIVER_RELIEVED", "You were replaced on this trip")
    raise err(403, "NOT_YOUR_TRIP", "This trip is not assigned to you")


async def _counts(session: AsyncSession, trip_id: uuid.UUID) -> dict[str, int]:
    res = await session.execute(
        select(TripRider.state, func.count()).where(TripRider.trip_id == trip_id).group_by(TripRider.state)
    )
    rows = dict(res.all())
    return {
        "total": sum(rows.values()),
        "waiting": rows.get(RiderState.waiting, 0),
        "boarded": rows.get(RiderState.boarded, 0),
        "checked_out": rows.get(RiderState.checked_out, 0),
        "not_going": rows.get(RiderState.not_going, 0),
        "absent": rows.get(RiderState.absent, 0),
    }


async def _rider_out(session: AsyncSession, r: TripRider, stops: dict[uuid.UUID, Stop]) -> dict[str, Any]:
    name, ident = await student_display(session, r.student_id)
    stop = stops.get(r.stop_id) if r.stop_id else None
    return {
        "student_id": str(r.student_id),
        "name": name,
        "identifier": ident,
        "stop_order": stop.stop_order if stop else None,
        "stop_name": stop.ar_name if stop else None,
        "pickup_time": hhmm(stop.pickup_time) if stop else None,
        "state": r.state.value,
        "boarded_at": r.boarded_at,
        "checked_out_at": r.checked_out_at,
        "checkout_reason": r.checkout_reason.value if r.checkout_reason else None,
        "checkout_note": r.checkout_note,
        "scan_method": r.scan_method.value if r.scan_method else None,
        "not_going_reason": r.going_not_reason.value if r.going_not_reason else None,
    }


async def riders_of_trip(session: AsyncSession, trip: Trip) -> list[dict[str, Any]]:
    stop_rows = (await session.scalars(select(Stop).where(Stop.line_id == trip.line_id))).all()
    stops = {s.id: s for s in stop_rows}
    rows = list((await session.scalars(select(TripRider).where(TripRider.trip_id == trip.id))).all())
    rows.sort(key=lambda r: (stops[r.stop_id].stop_order if r.stop_id in stops else 10_000))
    return [await _rider_out(session, r, stops) for r in rows]


async def _trip_out(session: AsyncSession, trip: Trip) -> dict[str, Any]:
    delays = (
        await session.scalars(select(TripDelay).where(TripDelay.trip_id == trip.id).order_by(TripDelay.reported_at))
    ).all()
    last_delay = delays[-1] if delays else None
    return {
        "trip_id": str(trip.id),
        "direction": trip.direction.value,
        "status": trip.status.value,
        "departure_time": hhmm(trip.departure_time),
        "started_at": trip.started_at,
        "ended_at": trip.ended_at,
        "counts": await _counts(session, trip.id),
        "riders": await riders_of_trip(session, trip),
        "delays": [
            {
                "delay_id": str(d.id),
                "minutes": d.minutes,
                "reason": d.reason.value,
                "note": d.note,
                "reported_at": d.reported_at,
            }
            for d in delays
        ],
        "sos": None,
        "last_delay_minutes": last_delay.minutes if last_delay else None,
    }


async def crew_today(session: AsyncSession, user: Account, lang: str) -> dict[str, Any]:
    today = cairo_today()
    await ensure_trips_for_date(session, today)
    uid = as_uuid(user.id)
    me_driver = await session.scalar(select(Driver.id).where(Driver.user_id == uid))
    cond = (Trip.driver_id == me_driver) if (user.role == "driver" and me_driver) else (Trip.supervisor_user_id == uid)
    trips = (
        await session.scalars(select(Trip).where(Trip.service_date == today, cond).order_by(Trip.direction.desc()))
    ).all()
    if not trips:
        if user.role == "driver" and me_driver:
            rep = await session.scalar(
                select(TripReplacement)
                .join(Trip, Trip.id == TripReplacement.trip_id)
                .where(TripReplacement.old_driver_id == me_driver, Trip.service_date == today)
                .order_by(TripReplacement.created_at.desc())
                .limit(1)
            )
            if rep:
                nd = await session.get(Driver, rep.new_driver_id) if rep.new_driver_id else None
                return {
                    "service_date": today,
                    "is_service_day": is_service_day(today),
                    "crew_role": user.role,
                    "relieved": {
                        "driver_name": nd.full_name if nd else None,
                        "driver_phone": nd.phone_number if nd else None,
                        "at": rep.created_at,
                    },
                    "trips": [],
                }
        raise err(404, "NO_ASSIGNMENT", "No line assigned to you today")
    line = await _get_line(session, trips[0].line_id)
    bus = await session.get(Bus, trips[0].bus_id)
    return {
        "service_date": today,
        "is_service_day": is_service_day(today),
        "crew_role": user.role,
        "line": {"id": str(line.id), "code": line.code, "name": pick_lang(lang, line.ar_name, line.en_name)},
        "bus": {
            "bus_id": str(bus.id),
            "bus_type": bus.bus_type.value,
            "plate": bus.plate_number,
            "seats": bus.capacity,
        },
        "stops": [
            {"name": pick_lang(lang, s.ar_name, s.en_name), "order": s.stop_order, "pickup_time": hhmm(s.pickup_time)}
            for s in line.stops
        ],
        "arrival_campus": {"from": hhmm(line.arrival_campus_from), "to": hhmm(line.arrival_campus_to)},
        "relieved": None,
        "trips": [await _trip_out(session, t) for t in trips],
    }


async def start_trip(session: AsyncSession, user: Account, trip_id: uuid.UUID) -> dict[str, Any]:
    trip = await _trip_or_404(session, trip_id)
    await _assert_crew_of_trip(session, user, trip)
    if trip.status == TripStatus.ended:
        raise err(409, "TRIP_ALREADY_ENDED")
    if trip.status == TripStatus.in_progress:
        raise err(409, "TRIP_ALREADY_STARTED")
    other = await session.scalar(
        select(Trip.id).where(
            Trip.service_date == trip.service_date,
            Trip.status == TripStatus.in_progress,
            or_(Trip.driver_id == trip.driver_id, Trip.supervisor_user_id == trip.supervisor_user_id),
        )
    )
    if other:
        raise err(409, "OTHER_TRIP_IN_PROGRESS")
    trip.status, trip.started_at = TripStatus.in_progress, utcnow()
    await session.commit()
    emit_event("trip.status", {"trip_id": str(trip.id), "status": "started"})
    return await _trip_out(session, trip)


async def end_trip(session: AsyncSession, user: Account, trip_id: uuid.UUID) -> dict[str, Any]:
    trip = await _trip_or_404(session, trip_id)
    await _assert_crew_of_trip(session, user, trip)
    if trip.status == TripStatus.ended:
        raise err(409, "TRIP_ALREADY_ENDED")
    if trip.status != TripStatus.in_progress:
        raise err(409, "TRIP_NOT_STARTED")
    now = utcnow()
    if trip.direction == TripDirection.outbound:
        waiting_riders = (
            await session.scalars(
                select(TripRider).where(TripRider.trip_id == trip.id, TripRider.state == RiderState.waiting)
            )
        ).all()
        for r in waiting_riders:
            r.state = RiderState.absent
            emit_event("attendance.event", {"student_id": str(r.student_id), "type": "absent", "notify_guardian": True})
    boarded_riders = (
        await session.scalars(
            select(TripRider).where(TripRider.trip_id == trip.id, TripRider.state == RiderState.boarded)
        )
    ).all()
    for r in boarded_riders:
        r.arrived_at = now
        emit_event("attendance.event", {"student_id": str(r.student_id), "type": "arrived"})
    trip.status, trip.ended_at = TripStatus.ended, now
    await session.commit()
    emit_event("trip.status", {"trip_id": str(trip.id), "status": "ended"})
    return await _trip_out(session, trip)


async def report_delay(session: AsyncSession, user: Account, trip_id: uuid.UUID, body: DelayIn) -> dict[str, Any]:
    trip = await _trip_or_404(session, trip_id)
    await _assert_crew_of_trip(session, user, trip)
    if body.minutes not in ALLOWED_DELAY_MINUTES:
        raise err(422, "VALIDATION_ERROR", f"minutes must be one of {sorted(ALLOWED_DELAY_MINUTES)}")
    dep = at_cairo(trip.service_date, trip.departure_time)
    now = utcnow()
    in_window = trip.status == TripStatus.in_progress or (dep - DELAY_WINDOW <= now <= dep + DELAY_WINDOW)
    if trip.status == TripStatus.ended or not in_window:
        raise err(409, "DELAY_OUT_OF_WINDOW")
    d = TripDelay(
        trip_id=trip.id,
        minutes=body.minutes,
        reason=body.reason,
        note=body.note,
        reported_by=as_uuid(user.id),
    )
    session.add(d)
    await session.commit()
    emit_event("announcement.delay", {"line_id": str(trip.line_id), "minutes": d.minutes, "reason": d.reason.value})
    return {
        "delay_id": str(d.id),
        "minutes": d.minutes,
        "reason": d.reason.value,
        "note": d.note,
        "reported_at": d.reported_at,
    }


async def scan(session: AsyncSession, user: Account, trip_id: uuid.UUID, body: ScanIn) -> dict[str, Any]:
    trip = await _trip_or_404(session, trip_id)
    await _assert_crew_of_trip(session, user, trip)
    if trip.status == TripStatus.ended:
        raise err(409, "TRIP_ALREADY_ENDED")
    if trip.status != TripStatus.in_progress:
        raise err(409, "TRIP_NOT_STARTED")
    if body.action == "checkout" and not body.reason:
        raise err(422, "REASON_REQUIRED")

    qr_claims: Optional[dict[str, Any]] = None
    if body.method == ScanMethod.manual:
        if not body.identifier:
            raise err(422, "VALIDATION_ERROR", "identifier is required for manual scan")
        student_id = await student_by_identifier(session, body.identifier)
        if not student_id:
            raise err(404, "STUDENT_NOT_FOUND")
    else:
        if not body.qr_token:
            raise err(422, "VALIDATION_ERROR", "qr_token is required for qr scan")
        try:
            qr_claims = verify_qr_token(body.qr_token, secret=get_qr_secret())
        except QRTokenError as exc:
            code = "CARD_EXPIRED" if "expired" in str(exc).lower() else "CARD_INVALID"
            raise err(400, code, str(exc)) from exc
        if str(qr_claims["line_id"]) != str(trip.line_id):
            raise err(409, "NOT_ON_THIS_TRIP", "QR line does not match trip line")
        student_id = as_uuid(qr_claims["student_id"])

    rider = await session.scalar(
        select(TripRider).where(TripRider.trip_id == trip.id, TripRider.student_id == student_id).with_for_update()
    )
    if not rider:
        raise err(409, "NOT_ON_THIS_TRIP")

    now = utcnow()
    if body.action == "board":
        if rider.state in (RiderState.boarded, RiderState.checked_out):
            raise err(409, "ALREADY_BOARDED")
        # Enforce bus seat capacity before boarding
        bus = await session.get(Bus, trip.bus_id)
        counts = await _counts(session, trip.id)
        if bus and counts["boarded"] >= bus.capacity:
            raise err(409, "BUS_CAPACITY_REACHED", "Bus has no available seats")
        if qr_claims is not None:
            try:
                await claim_qr_nonce(session, qr_claims)
            except ReplayDetected as exc:
                raise err(409, "CARD_ALREADY_USED", "QR token has already been used") from exc
        rider.state, rider.boarded_at = RiderState.boarded, now
        rider.going_not_reason = None
        ev = "boarded"
    else:
        if rider.state != RiderState.boarded:
            raise err(409, "NOT_ON_BOARD")
        if qr_claims is not None:
            try:
                await claim_qr_nonce(session, qr_claims)
            except ReplayDetected as exc:
                raise err(409, "CARD_ALREADY_USED", "QR token has already been used") from exc
        rider.state, rider.checked_out_at = RiderState.checked_out, now
        rider.checkout_reason, rider.checkout_note = body.reason, body.note
        ev = "checked_out"

    rider.scan_method, rider.scanned_by_user_id = body.method, as_uuid(user.id)
    await session.commit()
    emit_event("attendance.event", {"student_id": str(student_id), "type": ev, "trip_id": str(trip.id)})
    stop_rows = (await session.scalars(select(Stop).where(Stop.line_id == trip.line_id))).all()
    stops = {s.id: s for s in stop_rows}
    return {"rider": await _rider_out(session, rider, stops), "counts": await _counts(session, trip.id)}


# ---- Absences & My Attendance & Student Next Trip ----
async def _absence_cutoff(session: AsyncSession, line_id: uuid.UUID, d: date) -> datetime:
    first = await session.scalar(select(func.min(Stop.pickup_time)).where(Stop.line_id == line_id))
    return at_cairo(d, first or FALLBACK_FIRST_PICKUP)


def _absence_out(a: Absence) -> dict[str, Any]:
    return {
        "absence_id": str(a.id),
        "service_date": a.service_date,
        "reason": a.reason.value,
        "note": a.note,
        "cutoff_at": a.cutoff_at,
        "created_at": a.created_at,
    }


async def my_absences(session: AsyncSession, student_id: uuid.UUID) -> dict[str, Any]:
    line_id = await student_active_line_id(session, student_id)
    if not line_id:
        raise err(409, "NO_ACTIVE_SUBSCRIPTION")
    today, now = cairo_today(), utcnow()
    mine = (
        await session.scalars(
            select(Absence)
            .where(Absence.student_id == student_id, Absence.status == AbsenceStatus.active, Absence.service_date >= today)
            .order_by(Absence.service_date)
        )
    ).all()
    taken = {a.service_date for a in mine}
    reportable = []
    for i in range(ABSENCE_HORIZON_DAYS + 1):
        d = today + timedelta(days=i)
        cutoff = await _absence_cutoff(session, line_id, d)
        if is_service_day(d) and d not in taken and cutoff > now:
            reportable.append({"service_date": d, "cutoff_at": cutoff})
    return {"upcoming": [_absence_out(a) for a in mine], "reportable_days": reportable}


async def create_absence(session: AsyncSession, student_id: uuid.UUID, body: AbsenceIn) -> dict[str, Any]:
    line_id = await student_active_line_id(session, student_id)
    if not line_id:
        raise err(409, "NO_ACTIVE_SUBSCRIPTION")
    today = cairo_today()
    if (
        not is_service_day(body.service_date)
        or body.service_date < today
        or body.service_date > today + timedelta(days=ABSENCE_HORIZON_DAYS)
    ):
        raise err(422, "DATE_NOT_REPORTABLE")
    cutoff = await _absence_cutoff(session, line_id, body.service_date)
    if utcnow() >= cutoff:
        raise err(409, "ABSENCE_CUTOFF_PASSED")
    if await session.scalar(
        select(Absence.id).where(
            Absence.student_id == student_id,
            Absence.service_date == body.service_date,
            Absence.status == AbsenceStatus.active,
        )
    ):
        raise err(409, "ALREADY_REPORTED")
    a = Absence(
        student_id=student_id,
        service_date=body.service_date,
        reason=body.reason,
        note=body.note,
        cutoff_at=cutoff,
    )
    session.add(a)
    riders = (
        await session.scalars(
            select(TripRider)
            .join(Trip, Trip.id == TripRider.trip_id)
            .where(
                TripRider.student_id == student_id,
                Trip.service_date == body.service_date,
                TripRider.state == RiderState.waiting,
            )
        )
    ).all()
    for r in riders:
        r.state, r.going_not_reason = RiderState.not_going, body.reason
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise err(409, "ALREADY_REPORTED")
    emit_event("attendance.event", {"student_id": str(student_id), "type": "not_going", "service_date": str(body.service_date)})
    return _absence_out(a)


async def cancel_absence(session: AsyncSession, student_id: uuid.UUID, absence_id: uuid.UUID) -> dict[str, Any]:
    a = await session.get(Absence, absence_id)
    if not a or a.student_id != student_id or a.status != AbsenceStatus.active:
        raise err(404, "NOT_FOUND")
    if utcnow() >= a.cutoff_at:
        raise err(409, "ABSENCE_CUTOFF_PASSED")
    a.status, a.cancelled_at = AbsenceStatus.cancelled, utcnow()
    riders = (
        await session.scalars(
            select(TripRider)
            .join(Trip, Trip.id == TripRider.trip_id)
            .where(
                TripRider.student_id == student_id,
                Trip.service_date == a.service_date,
                TripRider.state == RiderState.not_going,
            )
        )
    ).all()
    for r in riders:
        r.state, r.going_not_reason = RiderState.waiting, None
    await session.commit()
    return {"ok": True}


_OUTCOME = {
    RiderState.boarded: "rode",
    RiderState.checked_out: "checked_out",
    RiderState.not_going: "not_going",
    RiderState.absent: "absent",
}


async def my_attendance(
    session: AsyncSession, student_id: uuid.UUID, lang: str, page: int, page_size: int, outcome: Optional[str]
) -> dict[str, Any]:
    base = (
        select(TripRider, Trip, Line, Stop)
        .join(Trip, Trip.id == TripRider.trip_id)
        .join(Line, Line.id == Trip.line_id)
        .outerjoin(Stop, Stop.id == TripRider.stop_id)
        .where(TripRider.student_id == student_id, TripRider.state != RiderState.waiting)
    )
    summary_res = await session.execute(
        select(TripRider.state, func.count()).where(TripRider.student_id == student_id).group_by(TripRider.state)
    )
    summary_rows = dict(summary_res.all())
    summary = {
        "rode": summary_rows.get(RiderState.boarded, 0),
        "absent": summary_rows.get(RiderState.absent, 0),
        "not_going": summary_rows.get(RiderState.not_going, 0),
        "checked_out": summary_rows.get(RiderState.checked_out, 0),
    }
    if outcome:
        inv = {v: k for k, v in _OUTCOME.items()}
        if outcome not in inv:
            raise err(422, "VALIDATION_ERROR", "unknown outcome")
        base = base.where(TripRider.state == inv[outcome])
    total = await session.scalar(select(func.count()).select_from(base.subquery()))
    rows = (
        await session.execute(
            base.order_by(Trip.service_date.desc(), Trip.departure_time.desc())
            .limit(page_size)
            .offset((page - 1) * page_size)
        )
    ).all()
    items = [
        {
            "trip_id": str(t.id),
            "service_date": t.service_date,
            "direction": t.direction.value,
            "line": pick_lang(lang, l.ar_name, l.en_name),
            "stop_name": pick_lang(lang, s.ar_name, s.en_name) if s else None,
            "outcome": _OUTCOME[r.state],
            "boarded_at": r.boarded_at,
            "arrived_at": r.arrived_at,
            "checked_out_at": r.checked_out_at,
            "checkout_reason": r.checkout_reason.value if r.checkout_reason else None,
        }
        for r, t, l, s in rows
    ]
    return {"items": items, "total": total or 0, "summary": summary}


async def next_trip_for_student(session: AsyncSession, student_id: uuid.UUID, lang: str) -> dict[str, Any]:
    today = cairo_today()
    if not is_service_day(today):
        return {"trip": None}
    await ensure_trips_for_date(session, today)
    row = (
        await session.execute(
            select(TripRider, Trip, Line, Bus, Stop)
            .join(Trip, Trip.id == TripRider.trip_id)
            .join(Line, Line.id == Trip.line_id)
            .join(Bus, Bus.id == Trip.bus_id)
            .outerjoin(Stop, Stop.id == TripRider.stop_id)
            .where(TripRider.student_id == student_id, Trip.service_date == today, Trip.status != TripStatus.ended)
            .order_by(Trip.departure_time.asc())
            .limit(1)
        )
    ).first()
    if not row:
        return {"trip": None}
    rider, trip, line, bus, stop = row
    drv = await session.get(Driver, trip.driver_id) if trip.driver_id else None
    pos = await session.get(BusLivePosition, bus.id)
    status_map = {"not_started": "scheduled", "in_progress": "approaching", "ended": "arrived"}
    return {
        "trip": {
            "trip_id": str(trip.id),
            "service_date": trip.service_date,
            "direction": trip.direction.value,
            "status": status_map[trip.status.value],
            "line": {"id": str(line.id), "code": line.code, "name": pick_lang(lang, line.ar_name, line.en_name)},
            "stop": {
                "id": str(stop.id),
                "name": pick_lang(lang, stop.ar_name, stop.en_name),
                "pickup_time": hhmm(stop.pickup_time),
            }
            if stop
            else None,
            "campus_arrival": {"from": hhmm(line.arrival_campus_from), "to": hhmm(line.arrival_campus_to)},
            "departure_time": hhmm(trip.departure_time),
            "bus": {
                "bus_type": bus.bus_type.value,
                "plate": bus.plate_number,
                "driver": {"name": drv.full_name, "phone": drv.phone_number} if drv else None,
            },
            "eta_minutes": None,
            "near_stop": None,
            "location_updated_at": pos.recorded_at if pos else None,
        }
    }


async def parent_child_day(session: AsyncSession, parent: Account, student_id: uuid.UUID, lang: str) -> dict[str, Any]:
    # Verify guardian link by phone match if auth_accounts has guardian link
    today = cairo_today()
    await ensure_trips_for_date(session, today)
    line_id = await student_active_line_id(session, student_id)
    if not line_id:
        return {"service_date": today, "status": "no_subscription", "events": [], "bus": None, "days_off": []}
    if not is_service_day(today):
        return {"service_date": today, "status": "no_service", "events": [], "bus": None, "days_off": []}
    row = (
        await session.execute(
            select(TripRider, Trip, Bus)
            .join(Trip, Trip.id == TripRider.trip_id)
            .join(Bus, Bus.id == Trip.bus_id)
            .where(TripRider.student_id == student_id, Trip.service_date == today, Trip.direction == TripDirection.outbound)
            .limit(1)
        )
    ).first()
    absences = (
        await session.scalars(
            select(Absence)
            .where(Absence.student_id == student_id, Absence.status == AbsenceStatus.active, Absence.service_date >= today)
            .order_by(Absence.service_date)
        )
    ).all()
    days_off = [
        {"service_date": a.service_date, "reason": a.reason.value, "note": a.note, "reported_at": a.created_at}
        for a in absences
    ]
    if not row:
        return {"service_date": today, "status": "waiting", "events": [], "bus": None, "days_off": days_off}
    rider, trip, bus = row
    drv = await session.get(Driver, trip.driver_id) if trip.driver_id else None
    events = []
    if rider.boarded_at:
        events.append({"type": "boarded", "at": rider.boarded_at, "detail": None})
    if rider.arrived_at:
        events.append({"type": "arrived", "at": rider.arrived_at, "detail": None})
    if rider.checked_out_at:
        events.append({"type": "checked_out", "at": rider.checked_out_at, "detail": rider.checkout_reason.value if rider.checkout_reason else None})
    status = rider.state.value
    if rider.state == RiderState.waiting and trip.status == TripStatus.in_progress:
        status = "bus_on_way"
    return {
        "service_date": today,
        "status": status,
        "events": events,
        "bus": {
            "plate": bus.plate_number,
            "bus_type": bus.bus_type.value,
            "driver": {"name": drv.full_name, "phone": drv.phone_number} if drv else None,
        },
        "days_off": days_off,
    }


# ---- Office: live, lines, attendance, CRUD, replacement ----
async def live_overview(session: AsyncSession) -> dict[str, Any]:
    today = cairo_today()
    await ensure_trips_for_date(session, today)
    now = utcnow()
    items = []
    trips = (
        await session.scalars(
            select(Trip).where(Trip.service_date == today, Trip.direction == TripDirection.outbound)
        )
    ).all()
    for t in trips:
        line = await session.get(Line, t.line_id)
        bus = await session.get(Bus, t.bus_id)
        drv = await session.get(Driver, t.driver_id) if t.driver_id else None
        pos = await session.get(BusLivePosition, t.bus_id)
        c = await _counts(session, t.id)
        delay = await session.scalar(
            select(TripDelay.minutes).where(TripDelay.trip_id == t.id).order_by(TripDelay.reported_at.desc()).limit(1)
        )
        replaced = bool(await session.scalar(select(TripReplacement.id).where(TripReplacement.trip_id == t.id).limit(1)))
        status = {"not_started": "not_started", "in_progress": "on_the_road", "ended": "arrived"}[t.status.value]
        items.append(
            {
                "line": {"id": str(line.id), "code": line.code, "name": line.ar_name},
                "trip_id": str(t.id),
                "bus": {
                    "plate": bus.plate_number,
                    "bus_type": bus.bus_type.value,
                    "driver_name": drv.full_name if drv else None,
                    "driver_phone": drv.phone_number if drv else None,
                    "replaced": replaced,
                },
                "status": status,
                "position": (
                    {
                        "lat": pos.lat,
                        "lng": pos.lng,
                        "heading": pos.heading,
                        "speed_kmh": pos.speed_kmh,
                        "recorded_at": pos.recorded_at,
                    }
                    if pos and t.status == TripStatus.in_progress
                    else None
                ),
                "leaves_at": at_cairo(t.service_date, t.departure_time),
                "subscribers": c["total"],
                "rode": c["boarded"] + c["checked_out"],
                "delay_minutes": delay or 0,
                "sos_open": await has_open_sos(session, t.id),
            }
        )
    return {"items": items, "generated_at": now, "campus_location": None}


async def admin_lines(session: AsyncSession) -> dict[str, Any]:
    lines = (await session.scalars(select(Line).options(selectinload(Line.stops)).order_by(Line.code))).all()
    used = await seats_used_by_line(session, [l.id for l in lines])
    items = []
    for l in lines:
        a = await session.scalar(
            select(LineAssignment).where(LineAssignment.line_id == l.id, LineAssignment.is_active.is_(True)).limit(1)
        )
        bus = await session.get(Bus, a.bus_id) if a else None
        drv = await session.get(Driver, a.driver_id) if (a and a.driver_id) else None
        items.append(
            {
                "id": str(l.id),
                "code": l.code,
                "name": l.ar_name,
                "stops": len(l.stops),
                "pickup_first": hhmm(first_pickup_time(l)),
                "subscribers": used.get(l.id, 0),
                "free_seats": max(l.total_seats - used.get(l.id, 0), 0),
                "bus": {"plate": bus.plate_number, "bus_type": bus.bus_type.value} if bus else None,
                "driver": {"name": drv.full_name, "phone": drv.phone_number} if drv else None,
            }
        )
    return {
        "items": items,
        "totals": {
            "lines": len(items),
            "subscribers": sum(i["subscribers"] for i in items),
            "free_seats": sum(i["free_seats"] for i in items),
        },
    }


async def admin_line_detail(session: AsyncSession, line_id: uuid.UUID) -> dict[str, Any]:
    line = await _get_line(session, line_id)
    today = cairo_today()
    trip = await session.scalar(
        select(Trip)
        .where(Trip.line_id == line.id, Trip.service_date == today, Trip.direction == TripDirection.outbound)
        .limit(1)
    )
    stops = {s.id: s for s in line.stops}
    students = []
    for r in await active_subscribers(session, line.id):
        n, i = await student_display(session, as_uuid(r.student_id))
        s = stops.get(as_uuid(r.stop_id)) if r.stop_id else None
        students.append({"student_id": str(r.student_id), "name": n, "identifier": i, "stop_name": s.ar_name if s else None})
    used = (await seats_used_by_line(session, [line.id])).get(line.id, 0)
    out = line_to_out(line, "ar", used)
    out.update({"students": students, "today_trip_id": str(trip.id) if trip else None})
    return out


async def admin_attendance(session: AsyncSession, line_id: uuid.UUID, d: date) -> dict[str, Any]:
    if d > cairo_today() or d < cairo_today() - timedelta(days=31):
        raise err(422, "DATE_INVALID")
    await _get_line(session, line_id)
    if not is_service_day(d):
        return {"is_service_day": False, "trip_status": "no_service", "counts": None, "riders": []}
    trip = await session.scalar(
        select(Trip).where(Trip.line_id == line_id, Trip.service_date == d, Trip.direction == TripDirection.outbound).limit(1)
    )
    if not trip:
        return {"is_service_day": True, "trip_status": "no_service", "counts": None, "riders": []}
    return {
        "is_service_day": True,
        "trip_status": trip.status.value,
        "counts": await _counts(session, trip.id),
        "riders": await riders_of_trip(session, trip),
    }


async def _replace_stops(session: AsyncSession, line: Line, stops: list[StopIn]) -> None:
    orders = [s.order for s in stops]
    if len(set(orders)) != len(orders):
        raise err(422, "VALIDATION_ERROR", "duplicate stop order")
    line.stops.clear()
    await session.flush()
    for s in stops:
        h, m = (int(x) for x in s.pickup_time.split(":")) if s.pickup_time else (None, None)
        line.stops.append(
            Stop(
                ar_name=s.ar_name,
                en_name=s.en_name,
                stop_order=s.order,
                pickup_time=time(h, m) if h is not None else None,
                lat=s.lat,
                lng=s.lng,
                note=s.note,
            )
        )


async def create_line(session: AsyncSession, user: Account, body: LineCreate) -> dict[str, Any]:
    if await session.scalar(select(Line.id).where(Line.code == body.code)):
        raise err(409, "CONFLICT", "line code already exists")
    line = Line(
        code=body.code,
        ar_name=body.ar_name,
        en_name=body.en_name,
        price_piasters=body.price_piasters,
        bus_type=body.bus_type,
        total_seats=body.total_seats or SEATS_BY_BUS_TYPE.get(body.bus_type.value if body.bus_type else "", 0),
    )
    session.add(line)
    await session.flush()
    await _replace_stops(session, line, body.stops)
    record_audit(as_uuid(user.id), "line_created", "operations", body.code)
    await session.commit()
    return await line_detail(session, user, line.id, "ar")


async def update_line(session: AsyncSession, user: Account, line_id: uuid.UUID, body: LineUpdate) -> dict[str, Any]:
    line = await _get_line(session, line_id)
    data = body.model_dump(exclude_unset=True)
    stops = data.pop("stops", None)
    for k, v in data.items():
        setattr(line, k, v)
    if stops is not None:
        await _replace_stops(session, line, body.stops or [])
    record_audit(as_uuid(user.id), "line_updated", "operations", line.code)
    await session.commit()
    return await line_detail(session, user, line.id, "ar")


async def set_return_time(session: AsyncSession, user: Account, body: ReturnTimeIn) -> dict[str, Any]:
    h, m = (int(x) for x in body.return_departure_time.split(":"))
    t = time(h, m)
    if not (RETURN_TIME_MIN <= t <= RETURN_TIME_MAX):
        raise err(422, "RETURN_TIME_OUT_OF_RANGE", "Return time must be between 12:00 and 20:00")
    q = select(Line)
    if body.line_ids:
        q = q.where(Line.id.in_(body.line_ids))
    lines = (await session.scalars(q)).all()
    if body.line_ids and len(lines) != len(set(body.line_ids)):
        raise err(404, "LINE_NOT_FOUND")
    for l in lines:
        l.return_departure_time = None if (not body.line_ids and t == DEFAULT_RETURN_TIME) else t
    record_audit(as_uuid(user.id), "return_time_changed", "timetable", ",".join(l.code for l in lines)[:200], body.return_departure_time)
    await session.commit()
    emit_event("announcement.service_change", {"line_ids": [str(l.id) for l in lines], "return_departure_time": body.return_departure_time})
    return await timetable(session)


async def timetable(session: AsyncSession) -> dict[str, Any]:
    lines = (await session.scalars(select(Line).options(selectinload(Line.stops)).order_by(Line.code))).all()
    return {
        "default_return_time": hhmm(DEFAULT_RETURN_TIME),
        "items": [
            {
                "line": l.code,
                "stop_count": len(l.stops),
                "first_pickup_time": hhmm(first_pickup_time(l)),
                "campus_arrival": hhmm(l.arrival_campus_to),
                "return_departure_time": hhmm(l.return_departure_time),
                "changed_by_name": None,
                "changed_at": l.updated_at,
            }
            for l in lines
        ],
    }


async def replacement_options(session: AsyncSession, trip_id: uuid.UUID) -> dict[str, Any]:
    trip = await _trip_or_404(session, trip_id)
    busy_bus = select(Trip.bus_id).where(Trip.service_date == trip.service_date, Trip.status != TripStatus.ended)
    busy_drv = select(Trip.driver_id).where(
        Trip.service_date == trip.service_date, Trip.status != TripStatus.ended, Trip.driver_id.is_not(None)
    )
    spares = (
        await session.scalars(select(Bus).where(Bus.is_spare.is_(True), Bus.is_active.is_(True), Bus.id.not_in(busy_bus)))
    ).all()
    drivers = (await session.scalars(select(Driver).where(Driver.is_active.is_(True), Driver.id.not_in(busy_drv)))).all()
    cur_bus = await session.get(Bus, trip.bus_id)
    cur_drv = await session.get(Driver, trip.driver_id) if trip.driver_id else None
    return {
        "current": {
            "bus": {"bus_id": str(cur_bus.id), "plate": cur_bus.plate_number},
            "driver": {"driver_id": str(cur_drv.id), "name": cur_drv.full_name} if cur_drv else None,
            "riders": (await _counts(session, trip.id))["total"],
        },
        "spare_buses": [
            {
                "bus_id": str(b.id),
                "plate": b.plate_number,
                "bus_type": b.bus_type.value,
                "seats": b.capacity,
                "driver": {"driver_id": str(b.default_driver_id)} if b.default_driver_id else None,
            }
            for b in spares
        ],
        "spare_drivers": [{"driver_id": str(d.id), "name": d.full_name, "phone": d.phone_number} for d in drivers],
    }


async def replace_on_trip(session: AsyncSession, user: Account, trip_id: uuid.UUID, body: ReplacementIn) -> dict[str, Any]:
    trip = await session.scalar(select(Trip).where(Trip.id == trip_id).with_for_update())
    if not trip:
        raise err(404, "NOT_FOUND", "Trip not found")
    if trip.status == TripStatus.ended:
        raise err(409, "TRIP_ALREADY_ENDED")
    if not body.bus_id and not body.driver_id:
        raise err(422, "NOTHING_TO_CHANGE")
    new_bus_id = body.bus_id or trip.bus_id
    new_driver_id = body.driver_id
    if body.bus_id:
        bus = await session.get(Bus, body.bus_id)
        clash = await session.scalar(
            select(Trip.id).where(
                Trip.bus_id == body.bus_id,
                Trip.service_date == trip.service_date,
                Trip.status != TripStatus.ended,
                Trip.id != trip.id,
            )
        )
        if not bus or not bus.is_active or clash:
            raise err(409, "BUS_NOT_AVAILABLE")
        new_driver_id = body.driver_id or bus.default_driver_id
    if new_driver_id:
        d = await session.get(Driver, new_driver_id)
        clash = await session.scalar(
            select(Trip.id).where(
                Trip.driver_id == new_driver_id,
                Trip.service_date == trip.service_date,
                Trip.status != TripStatus.ended,
                Trip.id != trip.id,
            )
        )
        if not d or not d.is_active or clash:
            raise err(409, "DRIVER_NOT_AVAILABLE")
    else:
        new_driver_id = trip.driver_id
    if new_bus_id == trip.bus_id and new_driver_id == trip.driver_id:
        raise err(422, "NOTHING_TO_CHANGE")

    rep = TripReplacement(
        trip_id=trip.id,
        old_bus_id=trip.bus_id,
        new_bus_id=new_bus_id,
        old_driver_id=trip.driver_id,
        new_driver_id=new_driver_id,
        reason=body.reason,
        note=body.note,
        sos_id=body.sos_id,
        by_user_id=as_uuid(user.id),
    )
    session.add(rep)
    trip.bus_id, trip.driver_id = new_bus_id, new_driver_id
    record_audit(as_uuid(user.id), "replacement_sent", "emergencies", str(trip.id), body.reason.value)
    await session.commit()
    emit_event("trip.status", {"trip_id": str(trip.id), "status": "replaced"})
    bus = await session.get(Bus, new_bus_id)
    drv = await session.get(Driver, new_driver_id) if new_driver_id else None
    return {
        "replacement_id": str(rep.id),
        "bus": {"bus_id": str(bus.id), "plate": bus.plate_number, "bus_type": bus.bus_type.value},
        "driver": {"driver_id": str(drv.id), "name": drv.full_name, "phone": drv.phone_number} if drv else None,
        "reason": rep.reason.value,
        "note": rep.note,
        "sos_id": str(rep.sos_id) if rep.sos_id else None,
        "by_name": user.name,
        "at": rep.created_at,
    }


# ---- Bus Company Portal (Abu El Hol) ----
async def bus_company_fleet(session: AsyncSession) -> dict[str, Any]:
    today = cairo_today()
    buses = (await session.scalars(select(Bus).where(Bus.is_active.is_(True)).order_by(Bus.bus_code))).all()
    items = []
    online = spare = 0
    for b in buses:
        trip = await session.scalar(select(Trip).where(Trip.bus_id == b.id, Trip.service_date == today).limit(1))
        status_today = "spare" if b.is_spare and not trip else "on_line"
        if status_today == "spare":
            spare += 1
        else:
            online += 1
        drv = await session.get(Driver, b.default_driver_id) if b.default_driver_id else None
        items.append(
            {
                "bus_id": str(b.id),
                "plate": b.plate_number,
                "bus_type": b.bus_type.value,
                "seats": b.capacity,
                "driver_name": drv.full_name if drv else None,
                "driver_phone": drv.phone_number if drv else None,
                "today": status_today,
                "line_id": str(trip.line_id) if trip else None,
            }
        )
    return {
        "items": items,
        "counts": {"total": len(items), "online": online, "spare": spare, "seats": sum(b.capacity for b in buses)},
    }


def _event_out(e: BusEventRequest, viewer_role: str) -> dict[str, Any]:
    allowed = ["confirm", "decline"] if (viewer_role == "bus_company" and e.status == EventRequestStatus.waiting_company) else []
    return {
        "event_id": str(e.id),
        "reference": e.reference,
        "kind": e.kind,
        "title": e.title,
        "event_date": e.event_date,
        "departs_at": hhmm(e.departs_at),
        "returns_at": hhmm(e.returns_at),
        "pickup": e.pickup,
        "destination": e.destination,
        "students_count": e.students_count,
        "bus_type": e.bus_type.value,
        "buses_requested": e.buses_requested,
        "seats_requested": e.seats_requested,
        "note": e.note,
        "status": e.status.value,
        "company_reply": (
            {
                "buses": e.company_reply_bus_ids or [],
                "note": e.company_reply_note,
                "at": e.company_reply_at,
            }
            if e.company_reply_at
            else None
        ),
        "allowed_actions": allowed,
    }


async def bus_company_requests(
    session: AsyncSession, viewer_role: str, status: Optional[str], page: int, page_size: int
) -> dict[str, Any]:
    q = select(BusEventRequest)
    if status:
        try:
            q = q.where(BusEventRequest.status == EventRequestStatus(status))
        except ValueError:
            raise err(422, "VALIDATION_ERROR", "unknown status")
    total = await session.scalar(select(func.count()).select_from(q.subquery()))
    rows = (
        await session.scalars(q.order_by(BusEventRequest.event_date.asc()).limit(page_size).offset((page - 1) * page_size))
    ).all()
    return {"items": [_event_out(r, viewer_role) for r in rows], "total": total or 0}


async def bus_company_request_detail(session: AsyncSession, viewer_role: str, event_id: uuid.UUID) -> dict[str, Any]:
    e = await session.get(BusEventRequest, event_id)
    if not e:
        raise err(404, "NOT_FOUND", "Event request not found")
    buses = (
        await session.scalars(select(Bus).where(Bus.is_active.is_(True)).order_by(Bus.is_spare.desc(), Bus.bus_code))
    ).all()
    available = [
        {
            "bus_id": str(b.id),
            "plate": b.plate_number,
            "bus_type": b.bus_type.value,
            "seats": b.capacity,
            "is_spare": b.is_spare,
        }
        for b in buses
    ]
    return {"event": _event_out(e, viewer_role), "available_buses": available}


async def bus_company_reply(
    session: AsyncSession, user: Account, event_id: uuid.UUID, body: BusCompanyReplyIn
) -> dict[str, Any]:
    e = await session.scalar(select(BusEventRequest).where(BusEventRequest.id == event_id).with_for_update())
    if not e:
        raise err(404, "NOT_FOUND")
    if e.status != EventRequestStatus.waiting_company:
        raise err(409, "EVENT_NOT_WAITING")
    if body.decision == "decline":
        if not body.note or len(body.note.strip()) < 5:
            raise err(422, "REASON_REQUIRED")
        e.status = EventRequestStatus.declined
        e.company_reply_bus_ids = []
    else:
        if not body.bus_ids or len(body.bus_ids) > e.buses_requested or len(set(body.bus_ids)) != len(body.bus_ids):
            raise err(422, "BUSES_INVALID")
        found = (await session.scalars(select(Bus.id).where(Bus.id.in_(body.bus_ids), Bus.is_active.is_(True)))).all()
        if len(found) != len(body.bus_ids):
            raise err(409, "BUS_NOT_AVAILABLE")
        e.status = EventRequestStatus.confirmed
        e.company_reply_bus_ids = [str(bid) for bid in body.bus_ids]
    e.company_reply_note = body.note.strip() if body.note else None
    e.company_reply_by = as_uuid(user.id)
    e.company_reply_at = utcnow()
    record_audit(as_uuid(user.id), f"event_{e.status.value}", "events", e.reference)
    await session.commit()
    return _event_out(e, user.role)
