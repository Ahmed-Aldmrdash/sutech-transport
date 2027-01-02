"""GPS ingestion with HMAC + nonce replay protection, live tracking, and SOS gateway adapter."""

import json
import os
import uuid
from app.common.i18n import person_name
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.auth.models import Account
from app.modules.operations import service as ops_service
from app.modules.operations.models import (
    Bus,
    BusLivePosition,
    Driver,
    Line,
    Stop,
    Trip,
    TripReplacement,
    TripRider,
    TripStatus,
    cairo_today,
    utcnow,
)
from app.modules.operations.schemas import GPSIngestIn
from app.modules.sos.gateway import GPSFix, TripSOSContext
from app.modules.sos.models import SOSReport
from app.security.gps import GPSAuthError, verify_gps_request
from app.security.nonces import ReplayDetected, claim_gps_nonce
from app.realtime.broker import publish_trip_event


def get_gps_device_secret(device_id: str) -> Optional[str]:
    """Per-device secret from SUTECH_GPS_DEVICE_SECRETS (JSON). No shared fallback key."""
    raw = os.getenv("SUTECH_GPS_DEVICE_SECRETS")
    if raw:
        try:
            mapping = json.loads(raw)
            if isinstance(mapping, dict) and device_id in mapping:
                return str(mapping[device_id])
        except json.JSONDecodeError:
            pass
    return None


async def ingest_gps_fix(
    session: AsyncSession,
    *,
    device_id: str,
    timestamp: str,
    nonce: str,
    signature: str,
    method: str,
    path: str,
    raw_body: bytes,
    payload: GPSIngestIn,
) -> dict[str, Any]:
    from app.modules.platform import keys as platform_keys
    from app.modules.platform.models import GpsDevice

    secret = get_gps_device_secret(device_id)
    # Devices in SUTECH_GPS_DEVICE_SECRETS (the older setup) skip the registry.
    device = None if secret else await session.scalar(select(GpsDevice).where(GpsDevice.device_id == device_id))
    if device is not None and not device.is_active:
        raise ops_service.err(401, "GPS_DEVICE_UNKNOWN", "Unknown GPS device")
    if not secret and device is not None:
        # Registered from the Transportation office's GPS page: the secret is derived, not stored.
        secret = platform_keys.derive_gps_secret(await platform_keys.gps_master_key(session), device_id, device.key_version)
    if not secret:
        raise ops_service.err(401, "GPS_DEVICE_UNKNOWN", "Unknown GPS device")

    try:
        verify_gps_request(
            device_id=device_id,
            secret=secret,
            method=method,
            path=path,
            timestamp=timestamp,
            nonce=nonce,
            signature=signature,
            body=raw_body,
        )
    except GPSAuthError as exc:
        raise ops_service.err(401, "GPS_AUTH_FAILED", str(exc)) from exc

    bus = await session.scalar(select(Bus).where(Bus.gps_device_id == device_id, Bus.is_active.is_(True)))
    if not bus:
        raise ops_service.err(404, "BUS_NOT_FOUND", "No active bus registered for this GPS device")

    today = cairo_today()
    active_trip = await session.scalar(
        select(Trip)
        .where(Trip.bus_id == bus.id, Trip.service_date == today, Trip.status == TripStatus.in_progress)
        .limit(1)
    )

    # Atomically claim nonce + upsert live bus position in a single transaction
    try:
        await claim_gps_nonce(session, device_id=device_id, nonce=nonce)
    except ReplayDetected as exc:
        raise ops_service.err(409, "GPS_REPLAY_DETECTED", "GPS nonce was already used") from exc

    recorded_at = payload.recorded_at or utcnow()
    pos = await session.get(BusLivePosition, bus.id)
    if pos is None:
        pos = BusLivePosition(
            bus_id=bus.id,
            trip_id=active_trip.id if active_trip else None,
            lat=payload.lat,
            lng=payload.lng,
            heading=payload.heading,
            speed_kmh=payload.speed_kmh,
            recorded_at=recorded_at,
        )
        session.add(pos)
    else:
        pos.trip_id = active_trip.id if active_trip else pos.trip_id
        pos.lat = payload.lat
        pos.lng = payload.lng
        pos.heading = payload.heading
        pos.speed_kmh = payload.speed_kmh
        pos.recorded_at = recorded_at
    if device is not None:
        device.last_seen_at = utcnow()
        device.last_lat, device.last_lng = payload.lat, payload.lng

    await session.commit()
    if active_trip:
        await publish_trip_event(session, active_trip.id, "bus.location", {
            "bus_id": str(bus.id), "trip_id": str(active_trip.id), "lat": pos.lat, "lng": pos.lng,
            "heading": pos.heading, "speed_kmh": pos.speed_kmh, "recorded_at": pos.recorded_at.isoformat(),
        }, include_guardians=True)
    ops_service.emit_event(
        "bus.location",
        {"bus_id": str(bus.id), "trip_id": str(pos.trip_id) if pos.trip_id else None, "lat": pos.lat, "lng": pos.lng},
    )
    return {"ok": True, "bus_id": str(bus.id), "trip_id": str(pos.trip_id) if pos.trip_id else None, "recorded_at": pos.recorded_at}


async def tracking_for_student(session: AsyncSession, student_id: uuid.UUID, lang: str) -> dict[str, Any]:
    line_id = await ops_service.student_active_line_id(session, student_id)
    if not line_id:
        return {"trip": None, "reason": "no_subscription", "next_departure_at": None}

    today = cairo_today()
    await ops_service.ensure_trips_for_date(session, today)
    row = (
        await session.execute(
            select(TripRider, Trip, Line, Bus, Stop)
            .join(Trip, Trip.id == TripRider.trip_id)
            .join(Line, Line.id == Trip.line_id)
            .join(Bus, Bus.id == Trip.bus_id)
            .outerjoin(Stop, Stop.id == TripRider.stop_id)
            .where(TripRider.student_id == student_id, Trip.service_date == today, Trip.status == TripStatus.in_progress)
            .limit(1)
        )
    ).first()
    if not row:
        return {"trip": None, "reason": "no_trip_now", "next_departure_at": None}

    rider, trip, line, bus, stop = row
    pos = await session.get(BusLivePosition, bus.id)
    drv = await session.get(Driver, trip.driver_id) if trip.driver_id else None
    return {
        "trip": {
            "trip_id": str(trip.id),
            "service_date": trip.service_date,
            "status": "approaching",
            "direction": trip.direction.value,
            "line": {"line_id": str(line.id), "code": line.code, "name": ops_service.pick_lang(lang, line.ar_name, line.en_name)},
            "bus": {
                "plate": bus.plate_number,
                "bus_type": bus.bus_type.value,
                "driver": {"name": person_name(drv.full_name, getattr(drv, "name_ar", None)), "phone": drv.phone_number} if drv else None,
            },
            "position": (
                {
                    "lat": pos.lat,
                    "lng": pos.lng,
                    "heading": pos.heading,
                    "speed_kmh": pos.speed_kmh,
                    "recorded_at": pos.recorded_at,
                }
                if pos
                else None
            ),
            "stop": {"name": ops_service.pick_lang(lang, stop.ar_name, stop.en_name),
                     "pickup_time": ops_service.hhmm(stop.pickup_time)} if stop else None,
            "campus_arrival": {"from":ops_service.hhmm(line.arrival_campus_from),"to":ops_service.hhmm(line.arrival_campus_to)},
            "stop_location": {"lat": stop.lat, "lng": stop.lng} if (stop and stop.lat is not None and stop.lng is not None) else None,
            "campus_location": {"lat":30.23319,"lng":31.70602},
            "eta_minutes": None,
            "near_stop": None,
            "trail": [],
        },
        "reason": None,
        "next_departure_at": None,
    }


class OperationsSOSGateway:
    """Adapter implementing app.modules.sos.gateway.SOSGateway for Mahmoud & Mohamed Ali."""

    async def trip_for_crew(
        self, session: AsyncSession, *, trip_id: str, actor: Account
    ) -> TripSOSContext | None:
        try:
            tid = uuid.UUID(trip_id)
        except ValueError:
            return None
        trip = await session.get(Trip, tid)
        if not trip:
            return None
        uid = ops_service.as_uuid(actor.id)
        me_driver = await session.scalar(select(Driver.id).where(Driver.user_id == uid))
        is_crew = (actor.role == "driver" and me_driver == trip.driver_id) or (
            actor.role == "supervisor" and ops_service.is_trip_supervisor(trip, uid)
        )
        if not is_crew:
            return None
        pos = await session.get(BusLivePosition, trip.bus_id)
        counts = await ops_service._counts(session, trip.id)
        return TripSOSContext(
            trip_id=str(trip.id),
            line_id=str(trip.line_id),
            bus_id=str(trip.bus_id),
            direction=trip.direction.value,
            status=trip.status.value,
            gps_fix=GPSFix(lat=pos.lat, lng=pos.lng, fix_at=pos.recorded_at) if pos else None,
            riders_on_board=counts["boarded"],
        )

    async def admin_details(self, session: AsyncSession, *, report: SOSReport) -> dict[str, object]:
        trip = await session.get(Trip, uuid.UUID(report.trip_id))
        if not trip:
            return {"raised_by_phone":report.raised_by_phone,"replacements":[],"campus_location":{"lat":30.23319,"lng":31.70602}}
        line = await session.get(Line, trip.line_id)
        bus = await session.get(Bus, trip.bus_id)
        drv = await session.get(Driver, trip.driver_id) if trip.driver_id else None
        from app.modules.auth.models import Account
        replacements=[]
        reps=(await session.scalars(select(TripReplacement).where(
            TripReplacement.trip_id==trip.id
        ).order_by(TripReplacement.created_at))).all()
        for rep in reps:
            rep_bus=await session.get(Bus,rep.new_bus_id)
            rep_driver=await session.get(Driver,rep.new_driver_id) if rep.new_driver_id else None
            by=await session.get(Account,rep.by_user_id)
            if rep_bus and rep_driver:
                replacements.append({"replacement_id":str(rep.id),"bus":{"bus_id":str(rep_bus.id),
                    "bus_type":rep_bus.bus_type.value,"plate":rep_bus.plate_number,"seats":rep_bus.capacity},
                    "driver":{"driver_id":str(rep_driver.id),"name": person_name(rep_driver.full_name, getattr(rep_driver, "name_ar", None)),"phone":rep_driver.phone_number},
                    "reason":rep.reason.value,"note":rep.note,"sos_id":str(rep.sos_id) if rep.sos_id else None,
                    "by_name":person_name(by.name, getattr(by, "name_ar", None)) if by else None,"at":rep.created_at})
        return {
            "line": {"line_id": str(line.id), "code": line.code, "name": line.ar_name} if line else None,
            "direction": trip.direction.value,
            "bus": {"bus_id": str(bus.id), "bus_type": bus.bus_type.value, "plate": bus.plate_number, "seats": bus.capacity}
            if bus
            else None,
            "driver": {"driver_id": str(drv.id), "name": person_name(drv.full_name, getattr(drv, "name_ar", None)), "phone": drv.phone_number} if drv else None,
            "raised_by_phone":report.raised_by_phone,
            "replacements":replacements,
            "campus_location":{"lat":30.23319,"lng":31.70602},
        }
