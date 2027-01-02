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

from app.common.i18n import person_name, place_name
from app.modules.auth.models import Account
from app.modules.operations.models import (
    Absence,
    DEFAULT_ARRIVAL,
    AbsenceStatus,
    Bus,
    BusEventRequest,
    BusOwner,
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
    LineMergeIn,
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
SEATS_BY_BUS_TYPE = {"minibus": 14, "coaster": 21, "midibus": 33, "large_bus": 50}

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


GUARDIAN_NOTES = {
    "child_not_going": ("لن يركب الحافلة", "أبلغ {name} أنه لن يركب حافلة الجامعة يوم {day}."),
    "child_boarded": ("ركب الحافلة", "ركب {name} حافلة الجامعة."),
    "child_checked_out": ("نزل من الحافلة أثناء الرحلة", "نزل {name} من الحافلة قبل الوصول."),
    "child_arrived": ("وصل إلى الجامعة", "وصلت الحافلة إلى الجامعة و{name} عليها."),
    "child_absent": ("لم يركب الحافلة", "وصلت الحافلة إلى الجامعة و{name} لم يركبها."),
}


async def notify_guardians(session: AsyncSession, student_id: uuid.UUID, kind: str, day: Optional[date] = None) -> None:
    """Add a notification for every guardian linked to the student (saved with the caller's commit)."""
    from app.modules.community.models import Notification

    guardians = (
        await session.execute(
            text("SELECT guardian_account_id FROM guardian_student_links WHERE student_account_id = :s"),
            {"s": str(student_id)},
        )
    ).scalars().all()
    if not guardians:
        return
    name, _ = await student_display(session, student_id)
    title, body = GUARDIAN_NOTES[kind]
    for guardian_id in guardians:
        session.add(Notification(
            account_id=guardian_id,
            kind=kind,
            title=title,
            body=body.format(name=name, day=day.strftime("%d/%m/%Y") if day else ""),
            link_target="child_day",
            link_id=str(student_id),
        ))


def add_notification(
    session: AsyncSession, account_id: Any, kind: str, title: str, body: str,
    target: Optional[str] = None, target_id: Optional[str] = None,
) -> None:
    """Queue one in-app notification (saved with the caller's commit)."""
    if not account_id:
        return
    from app.modules.community.models import Notification

    session.add(Notification(account_id=account_id, kind=kind, title=title[:200], body=body[:1000],
                             link_target=target, link_id=target_id))


async def guardians_of(session: AsyncSession, student_id: uuid.UUID) -> list[Any]:
    return list((
        await session.execute(
            text("SELECT guardian_account_id FROM guardian_student_links WHERE student_account_id = :s"),
            {"s": str(student_id)},
        )
    ).scalars().all())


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
    return (person_name(acc.name, getattr(acc, "name_ar", None)), acc.identifier) if acc else ("", "")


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
        "line_id": str(line.id),
        "code": line.code,
        "name": pick_lang(lang, line.ar_name, line.en_name),
        "name_ar": line.ar_name,
        "name_en": line.en_name,
        "price_piasters": line.price_piasters,
        "bus_type": line.bus_type.value if line.bus_type else None,
        "seats_total": line.total_seats,
        "available_seats": max(line.total_seats - used, 0),
        "seats_available": max(line.total_seats - used, 0),
        "stop_count": len(line.stops),
        "first_pickup_time": hhmm(first_pickup_time(line)),
        "campus_arrival": {"from": hhmm(line.arrival_campus_from), "to": hhmm(line.arrival_campus_to)},
        "return_departure_time": hhmm(line.return_departure_time or DEFAULT_RETURN_TIME),
        "stops": [
            {
                "stop_id": str(s.id),
                "name": pick_lang(lang, s.ar_name, s.en_name),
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
    lines = sorted((
        await session.scalars(select(Line).options(selectinload(Line.stops)).where(Line.is_active.is_(True)))
    ).all(), key=lambda l: line_code_key(l.code))
    used = await seats_used_by_line(session, [l.id for l in lines])
    return [line_to_out(l, lang, used.get(l.id, 0)) for l in lines]


async def line_detail(session: AsyncSession, user: Account, line_id: uuid.UUID, lang: str) -> dict[str, Any]:
    line = await _get_line(session, line_id)
    used = (await seats_used_by_line(session, [line.id])).get(line.id, 0)
    out = line_to_out(line, lang, used)
    from app.modules.operations.planning import bus_details_visible, placement_of_student

    visible, reveal = await bus_details_visible(session)
    is_office_or_crew = user.role in OFFICE_ROLES + CREW_ROLES
    subscribed = not is_office_or_crew and await session.scalar(text(
        "SELECT 1 FROM subscriptions WHERE student_id = :u AND line_id = :l "
        "AND status IN ('reserved','payment_review','active') LIMIT 1"
    ), {"u": as_uuid(user.id), "l": line.id})
    # Students see only the line and its stops; their own bus shows from the day the university set.
    if is_office_or_crew:
        a = await session.scalar(
            select(LineAssignment).where(LineAssignment.line_id == line.id, LineAssignment.is_active.is_(True)).limit(1)
        )
    elif subscribed and visible:
        a = await placement_of_student(session, line.id, as_uuid(user.id))
    else:
        a = None
    out["bus_details_from"] = reveal
    out["bus_pending"] = bool(subscribed and not visible)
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
            "driver": {"name": person_name(d.full_name, getattr(d, "name_ar", None)), "phone": d.phone_number if show_phone else None} if d else None,
        }
    out["bus"] = bus_out
    return out


# ---- Trips & Crew ----
async def _build_roster(session: AsyncSession, trip: Trip) -> None:
    """The trip's riders: the line's active subscribers that this bus carries (see planning)."""
    from app.modules.operations.planning import sync_roster

    await sync_roster(session, trip)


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
            (TripDirection.outbound, line.morning_departure_time or first_pickup_time(line) or FALLBACK_FIRST_PICKUP),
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
                supervisor_user_ids=[str(x) for x in (a.supervisor_user_ids or [])]
                or ([str(a.supervisor_user_id)] if a.supervisor_user_id else []),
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


def is_trip_supervisor(trip: Trip, user_id: Any) -> bool:
    """Any of the bus's supervisors (a bus can have several; the first is also in supervisor_user_id)."""
    uid = str(user_id)
    return str(trip.supervisor_user_id) == uid or uid in [str(x) for x in (trip.supervisor_user_ids or [])]


async def _assert_crew_of_trip(session: AsyncSession, user: Account, trip: Trip) -> None:
    uid = as_uuid(user.id)
    me_driver = await session.scalar(select(Driver.id).where(Driver.user_id == uid))
    if user.role == "driver" and me_driver and me_driver == trip.driver_id:
        return
    if user.role == "supervisor" and is_trip_supervisor(trip, uid):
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
    from app.modules.community.models import DisciplineRecord

    today = cairo_today()
    rider_ids = select(TripRider.student_id).where(TripRider.trip_id == trip_id)
    suspended = await session.scalar(
        select(func.count(func.distinct(DisciplineRecord.student_id))).where(
            DisciplineRecord.student_id.in_(rider_ids),
            DisciplineRecord.action.in_(("suspension", "ban")),
            DisciplineRecord.starts_on <= today,
            or_(DisciplineRecord.ends_on.is_(None), DisciplineRecord.ends_on >= today),
            DisciplineRecord.lifted_at.is_(None),
        )
    )
    return {
        "total": sum(rows.values()),
        "waiting": rows.get(RiderState.waiting, 0),
        "boarded": rows.get(RiderState.boarded, 0),
        "checked_out": rows.get(RiderState.checked_out, 0),
        "not_going": rows.get(RiderState.not_going, 0),
        "suspended": suspended or 0,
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
        "stop_name": place_name(stop.ar_name, stop.en_name) if stop else None,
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
    starter = await session.get(Account, trip.started_by_user_id) if trip.started_by_user_id else None
    ender = await session.get(Account, trip.ended_by_user_id) if trip.ended_by_user_id else None
    replacement = await session.scalar(select(TripReplacement).where(
        TripReplacement.trip_id == trip.id
    ).order_by(TripReplacement.created_at.desc()).limit(1))
    replacement_out = None
    if replacement:
        replacement_bus = await session.get(Bus, replacement.new_bus_id)
        replacement_driver = await session.get(Driver, replacement.new_driver_id) if replacement.new_driver_id else None
        if replacement_bus:
            replacement_out = {"bus_type":replacement_bus.bus_type.value,"plate":replacement_bus.plate_number,
                "driver_name":person_name(replacement_driver.full_name, getattr(replacement_driver, "name_ar", None)) if replacement_driver else "",
                "driver_phone":replacement_driver.phone_number if replacement_driver else "","at":replacement.created_at}
    from app.modules.sos.models import SOSReport
    sos_row = await session.scalar(select(SOSReport).where(SOSReport.trip_id == str(trip.id)).order_by(SOSReport.created_at.desc()).limit(1))
    sos_out = {"id":str(sos_row.id),"type":sos_row.type,"status":sos_row.status,"created_at":sos_row.created_at} if sos_row else None
    return {
        "trip_id": str(trip.id),
        "direction": trip.direction.value,
        "status": trip.status.value,
        "departure_time": hhmm(trip.departure_time),
        "started_at": trip.started_at,
        "ended_at": trip.ended_at,
        "started_by":{"name":person_name(starter.name,starter.name_ar),"role":starter.role} if starter else None,
        "ended_by":{"name":person_name(ender.name,ender.name_ar),"role":ender.role} if ender else None,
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
        "sos": sos_out,
        "replacement": replacement_out,
    }


async def crew_today(session: AsyncSession, user: Account, lang: str) -> dict[str, Any]:
    today = cairo_today()
    await ensure_trips_for_date(session, today)
    uid = as_uuid(user.id)
    me_driver = await session.scalar(select(Driver.id).where(Driver.user_id == uid))
    cond = (Trip.driver_id == me_driver) if (user.role == "driver" and me_driver) else or_(
        Trip.supervisor_user_id == uid, Trip.supervisor_user_ids.contains([str(uid)])
    )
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
                    "line": None,
                    "bus": None,
                    "stops": [],
                    "campus_arrival": {"from": hhmm(DEFAULT_ARRIVAL[0]), "to": hhmm(DEFAULT_ARRIVAL[1])},
                    "relieved": {
                        "driver_name": person_name(nd.full_name, getattr(nd, "name_ar", None)) if nd else None,
                        "driver_phone": nd.phone_number if nd else None,
                        "at": rep.created_at,
                    },
                    "trips": [],
                    "assigned": None,
                }
        # No trips today (a weekend, a holiday): the crew still has a home line and bus, so the
        # app shows "no trips today" with them instead of "you are not on any bus".
        home = await session.scalar(select(LineAssignment).where(
            LineAssignment.is_active.is_(True),
            (LineAssignment.driver_id == me_driver) if (user.role == "driver" and me_driver)
            else or_(LineAssignment.supervisor_user_id == uid, LineAssignment.supervisor_user_ids.contains([str(uid)])),
        ).order_by(LineAssignment.created_at.desc()).limit(1))
        if not home:
            raise err(404, "NO_ASSIGNMENT", "No line assigned to you today")
        line = await _get_line(session, home.line_id)
        bus = await session.get(Bus, home.bus_id)
        line_ref = {"line_id": str(line.id), "code": line.code, "name": pick_lang(lang, line.ar_name, line.en_name)}
        return {
            "service_date": today,
            "is_service_day": False,
            "crew_role": user.role,
            "line": line_ref,
            "bus": {"bus_id": str(bus.id), "bus_type": bus.bus_type.value, "plate": bus.plate_number, "seats": bus.capacity},
            "stops": [
                {"name": pick_lang(lang, s.ar_name, s.en_name), "order": s.stop_order, "pickup_time": hhmm(s.pickup_time)}
                for s in line.stops
            ],
            "campus_arrival": {"from": hhmm(line.arrival_campus_from), "to": hhmm(line.arrival_campus_to)},
            "relieved": None,
            "trips": [],
            "assigned": None,
        }
    line = await _get_line(session, trips[0].line_id)
    bus = await session.get(Bus, trips[0].bus_id)
    assignment_filter = (LineAssignment.driver_id == me_driver) if user.role == "driver" else or_(
        LineAssignment.supervisor_user_id == uid, LineAssignment.supervisor_user_ids.contains([str(uid)])
    )
    assignment = await session.scalar(select(LineAssignment).where(
        LineAssignment.line_id == line.id, LineAssignment.is_active.is_(True), assignment_filter,
    ).order_by(LineAssignment.created_at.desc()).limit(1))
    line_ref = {"line_id": str(line.id), "code": line.code, "name": pick_lang(lang, line.ar_name, line.en_name)}
    return {
        "service_date": today,
        "is_service_day": is_service_day(today),
        "crew_role": user.role,
        "line": line_ref,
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
        "campus_arrival": {"from": hhmm(line.arrival_campus_from), "to": hhmm(line.arrival_campus_to)},
        "relieved": None,
        "trips": [await _trip_out(session, t) for t in trips],
        "assigned": {"home_line":line_ref,"at":assignment.created_at if assignment else trips[0].created_at},
    }


async def start_trip(session: AsyncSession, user: Account, trip_id: uuid.UUID) -> dict[str, Any]:
    trip = await _trip_or_404(session, trip_id)
    await _assert_crew_of_trip(session, user, trip)
    if trip.status == TripStatus.ended:
        raise err(409, "TRIP_ALREADY_ENDED")
    if trip.status == TripStatus.in_progress:
        raise err(409, "TRIP_ALREADY_STARTED")
    # The same driver, or a supervisor of this bus, already on another running trip that day.
    crew = [Trip.driver_id == trip.driver_id] if trip.driver_id else []
    sups = {str(x) for x in (trip.supervisor_user_ids or [])}
    if trip.supervisor_user_id:
        sups.add(str(trip.supervisor_user_id))
    for sup in sups:
        crew.append(Trip.supervisor_user_ids.contains([sup]))
        crew.append(Trip.supervisor_user_id == as_uuid(sup))
    other = (
        await session.scalar(
            select(Trip.id).where(
                Trip.id != trip.id,
                Trip.service_date == trip.service_date,
                Trip.status == TripStatus.in_progress,
                or_(*crew),
            )
        )
        if crew
        else None
    )
    if other:
        raise err(409, "OTHER_TRIP_IN_PROGRESS")
    trip.status, trip.started_at, trip.started_by_user_id = TripStatus.in_progress, utcnow(), as_uuid(user.id)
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
            await notify_guardians(session, r.student_id, "child_absent")
            emit_event("attendance.event", {"student_id": str(r.student_id), "type": "absent", "notify_guardian": True})
    else:
        for r in (await session.scalars(
            select(TripRider).where(TripRider.trip_id == trip.id, TripRider.state == RiderState.waiting)
        )).all():
            r.state = RiderState.absent
    boarded_riders = (
        await session.scalars(
            select(TripRider).where(TripRider.trip_id == trip.id, TripRider.state == RiderState.boarded)
        )
    ).all()
    for r in boarded_riders:
        r.arrived_at = now
        if trip.direction == TripDirection.outbound:
            await notify_guardians(session, r.student_id, "child_arrived")
        emit_event("attendance.event", {"student_id": str(r.student_id), "type": "arrived"})
    trip.status, trip.ended_at, trip.ended_by_user_id = TripStatus.ended, now, as_uuid(user.id)
    await session.commit()
    emit_event("trip.status", {"trip_id": str(trip.id), "status": "ended"})
    return await _trip_out(session, trip)


DELAY_REASON_AR = {
    "traffic": "الزحام",
    "breakdown": "عطل",
    "weather": "الطقس",
    "closed_road": "طريق مغلق",
}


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
    line = await session.get(Line, trip.line_id)
    reason_ar = DELAY_REASON_AR.get(body.reason.value, "")
    text_ar = f"حافلة خط {line.code if line else ''} متأخرة نحو {body.minutes} دقيقة" + (f" بسبب {reason_ar}" if reason_ar else "") + "."
    riders = (await session.scalars(
        select(TripRider).where(TripRider.trip_id == trip.id, TripRider.state.in_([RiderState.waiting, RiderState.boarded]))
    )).all()
    for r in riders:
        add_notification(session, r.student_id, "bus_delayed", "تأخير الحافلة", text_ar, "tracking")
        for guardian_id in await guardians_of(session, r.student_id):
            add_notification(session, guardian_id, "bus_delayed", "تأخير الحافلة", text_ar, "child_day", str(r.student_id))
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
        from app.modules.subscriptions.router import verify_card_token

        try:
            qr_claims = verify_qr_token(body.qr_token, secret=get_qr_secret())
        except QRTokenError as exc:
            if "expired" in str(exc).lower():
                raise err(400, "CARD_EXPIRED", str(exc)) from exc
            # The digital card (GET /card/me) signs its QR with the card's Ed25519 key, not this HMAC secret.
            card = await verify_card_token(session, body.qr_token)
            qr_claims = {"student_id": str(card["user_id"]), "line_id": str(card["line_id"]),
                         "jti": card["jti"], "exp": card["exp"]}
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
        if rider.state == RiderState.boarded:
            raise err(409, "ALREADY_BOARDED")
        if rider.state == RiderState.checked_out:
            raise err(409, "ALREADY_CHECKED_OUT")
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
    if trip.direction == TripDirection.outbound:
        await notify_guardians(session, student_id, "child_boarded" if ev == "boarded" else "child_checked_out")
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
    await notify_guardians(session, student_id, "child_not_going", body.service_date)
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
    name, _ = await student_display(session, student_id)
    for guardian_id in await guardians_of(session, student_id):
        add_notification(
            session, guardian_id, "child_not_going", "سيركب الحافلة",
            f"ألغى {name} إبلاغ «لن أذهب» ليوم {a.service_date.strftime('%d/%m/%Y')}، وسيركب الحافلة كالمعتاد.",
            "child_day", str(student_id),
        )
    await session.commit()
    return await my_absences(session, student_id)


_OUTCOME = {
    RiderState.boarded: "rode",
    RiderState.checked_out: "checked_out",
    RiderState.not_going: "not_going",
    RiderState.absent: "absent",
}


CHECKOUT_REASON_TEXT = {
    "unwell": ("شعر بتعب", "Felt unwell"),
    "guardian_pickup": ("ولي الأمر استلمه", "Picked up by a guardian"),
    "personal": ("سبب شخصي", "Personal reason"),
    "other": ("سبب آخر", "Other reason"),
}


def checkout_reason_text(lang: str, reason: Any) -> Optional[str]:
    if not reason:
        return None
    ar, en = CHECKOUT_REASON_TEXT.get(reason.value, (reason.value, reason.value))
    return pick_lang(lang, ar, en)


def line_summary(lang: str, line: Line) -> dict[str, Any]:
    return {"line_id": str(line.id), "code": line.code, "name": pick_lang(lang, line.ar_name, line.en_name) or ""}


def trip_record(lang: str, rider: TripRider, trip: Trip, line: Line, stop: Optional[Stop]) -> dict[str, Any]:
    """One trip as the rider's history shows it (contract: tripRecord)."""
    return {
        "trip_id": str(trip.id),
        "service_date": trip.service_date,
        "direction": trip.direction.value,
        "line": line_summary(lang, line),
        "stop_name": (pick_lang(lang, stop.ar_name, stop.en_name) or "") if stop else "",
        "outcome": _OUTCOME[rider.state],
        "boarded_at": rider.boarded_at,
        "arrived_at": rider.arrived_at,
        "checked_out_at": rider.checked_out_at,
        "checkout_reason": checkout_reason_text(lang, rider.checkout_reason),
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
        if outcome == "suspended":
            # A suspended day has no rider row of its own: the filter is valid, the list is empty.
            return {"items": [], "total": 0, "summary": summary}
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
    items = [trip_record(lang, r, t, l, st) for r, t, l, st in rows]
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
            "line": {"line_id": str(line.id), "code": line.code, "name": pick_lang(lang, line.ar_name, line.en_name)},
            "stop": {
                "name": pick_lang(lang, stop.ar_name, stop.en_name),
                "pickup_time": hhmm(stop.pickup_time),
            }
            if stop
            else None,
            "campus_arrival": {"from": hhmm(line.arrival_campus_from), "to": hhmm(line.arrival_campus_to)},
            "return_departure_time": hhmm(line.return_departure_time or DEFAULT_RETURN_TIME),
            "departure_time": hhmm(trip.departure_time),
            "bus": {
                "bus_type": bus.bus_type.value,
                "plate": bus.plate_number,
                "driver": {"name": person_name(drv.full_name, getattr(drv, "name_ar", None)), "phone": drv.phone_number} if drv else None,
            },
            "eta_minutes": None,
            "near_stop": None,
            "location_updated_at": pos.recorded_at if pos else None,
        }
    }


async def parent_child_day(session: AsyncSession, parent: Account, student_id: uuid.UUID, lang: str) -> dict[str, Any]:
    """Where the guardian's child is in today's trip to campus (contract: parent.getChildDay).

    The router checks the guardian link before this runs.
    """
    today = cairo_today()
    await ensure_trips_for_date(session, today)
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
    recent_rows = (
        await session.execute(
            select(TripRider, Trip, Line, Stop)
            .join(Trip, Trip.id == TripRider.trip_id)
            .join(Line, Line.id == Trip.line_id)
            .outerjoin(Stop, Stop.id == TripRider.stop_id)
            .where(
                TripRider.student_id == student_id,
                Trip.direction == TripDirection.outbound,
                Trip.service_date < today,
                TripRider.state != RiderState.waiting,
            )
            .order_by(Trip.service_date.desc())
            .limit(5)
        )
    ).all()
    recent = [trip_record(lang, r, t, l, st) for r, t, l, st in recent_rows]
    base = {"student_id": str(student_id), "service_date": today, "trip": None, "events": [], "recent": recent, "days_off": days_off}

    line_id = await student_active_line_id(session, student_id)
    if not line_id:
        return {**base, "status": "no_subscription"}
    line = await session.get(Line, line_id)
    stop_id = await session.scalar(
        text(
            "SELECT stop_id FROM subscriptions WHERE student_id = :s AND status = 'active' "
            "ORDER BY activated_at DESC NULLS LAST LIMIT 1"
        ),
        {"s": student_id},
    )
    row = (
        await session.execute(
            select(TripRider, Trip, Bus)
            .join(Trip, Trip.id == TripRider.trip_id)
            .join(Bus, Bus.id == Trip.bus_id)
            .where(TripRider.student_id == student_id, Trip.service_date == today, Trip.direction == TripDirection.outbound)
            .limit(1)
        )
    ).first()
    rider, trip, bus = row if row else (None, None, None)
    if bus is None:
        assignment = await session.scalar(
            select(LineAssignment).where(LineAssignment.line_id == line_id, LineAssignment.is_active.is_(True)).limit(1)
        )
        bus = await session.get(Bus, assignment.bus_id) if assignment else None
    stop_key = rider.stop_id if rider and rider.stop_id else (as_uuid(stop_id) if stop_id else None)
    stop = await session.get(Stop, stop_key) if stop_key else None
    driver_id = (trip.driver_id if trip else None) or (bus.default_driver_id if bus else None)
    drv = await session.get(Driver, driver_id) if driver_id else None
    base["trip"] = {
        "line": line_summary(lang, line),
        "stop": {
            "name": (pick_lang(lang, stop.ar_name, stop.en_name) or "") if stop else "",
            "pickup_time": hhmm(stop.pickup_time) if stop else None,
        },
        "campus_arrival": {"from": hhmm(line.arrival_campus_from), "to": hhmm(line.arrival_campus_to)},
        "bus": {
            "bus_type": bus.bus_type.value if bus else (line.bus_type.value if line.bus_type else "coaster"),
            "plate": bus.plate_number if bus else "",
            "driver": {"name": person_name(drv.full_name, getattr(drv, "name_ar", None)), "phone": drv.phone_number} if drv else None,
        },
    }
    if not is_service_day(today):
        return {**base, "status": "no_service"}

    events: list[dict[str, Any]] = []
    off_today = next((a for a in absences if a.service_date == today), None)
    if off_today:
        events.append({"kind": "not_going", "at": off_today.created_at, "detail": off_today.note})
    if trip and trip.started_at:
        events.append({"kind": "bus_left", "at": trip.started_at, "detail": None})
    if rider and rider.boarded_at:
        events.append({"kind": "boarded", "at": rider.boarded_at, "detail": base["trip"]["stop"]["name"] or None})
    if rider and rider.checked_out_at:
        events.append({"kind": "checked_out", "at": rider.checked_out_at, "detail": checkout_reason_text(lang, rider.checkout_reason)})
    if rider and rider.arrived_at:
        events.append({"kind": "arrived", "at": rider.arrived_at, "detail": None})
    if rider and rider.state == RiderState.absent:
        events.append({"kind": "absent", "at": (trip.ended_at if trip and trip.ended_at else utcnow()), "detail": None})
    events.sort(key=lambda e: e["at"])

    if off_today or (rider and rider.state == RiderState.not_going):
        status = "not_going"
    elif rider is None or rider.state == RiderState.waiting:
        status = "bus_on_way" if trip and trip.status == TripStatus.in_progress else "waiting"
    elif rider.state == RiderState.boarded:
        status = "arrived" if rider.arrived_at else "boarded"
    else:
        status = rider.state.value  # checked_out or absent
    return {**base, "status": status, "events": events}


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
                "line": {"line_id": str(line.id), "code": line.code, "name": place_name(line.ar_name, line.en_name)},
                "trip_id": str(t.id),
                "bus": {
                    "plate": bus.plate_number,
                    "bus_type": bus.bus_type.value,
                    "driver_name": person_name(drv.full_name, getattr(drv, "name_ar", None)) if drv else "",
                    "driver_phone": drv.phone_number if drv else "",
                },
                "replaced": replaced,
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
                "near_stop": None,
                "progress": 0.0,
                "leaves_at": hhmm(t.departure_time),
                "subscribers": c["total"],
                "rode": c["boarded"] + c["checked_out"],
                "delay_minutes": delay or None,
                "sos_open": await has_open_sos(session, t.id),
            }
        )
    return {"items": items, "generated_at": now, "campus_location": {"lat":30.23319,"lng":31.70602}}


async def admin_lines(session: AsyncSession) -> dict[str, Any]:
    lines = sorted((await session.scalars(select(Line).options(selectinload(Line.stops)).where(Line.is_active.is_(True)))).all(),
                   key=lambda l: line_code_key(l.code))
    used = await seats_used_by_line(session, [l.id for l in lines])
    subscription_counts = (await session.execute(text(
        "SELECT line_id, "
        "COUNT(*) FILTER (WHERE status = 'active') AS subscribers, "
        "COUNT(*) FILTER (WHERE status IN ('reserved','payment_review')) AS reserved "
        "FROM subscriptions GROUP BY line_id"
    ))).all()
    counts_by_line = {as_uuid(r.line_id): (int(r.subscribers), int(r.reserved)) for r in subscription_counts}
    items = []
    total_subscribers = total_reserved = total_seats_free = 0
    for l in lines:
        a = await session.scalar(
            select(LineAssignment).where(LineAssignment.line_id == l.id, LineAssignment.is_active.is_(True)).limit(1)
        )
        bus = await session.get(Bus, a.bus_id) if a else None
        drv = await session.get(Driver, a.driver_id) if (a and a.driver_id) else None
        subscribers, reserved = counts_by_line.get(l.id, (0, 0))
        free = max(l.total_seats - subscribers - reserved, 0)
        total_subscribers += subscribers
        total_reserved += reserved
        total_seats_free += free
        items.append({
            "line": {"line_id": str(l.id), "code": l.code, "name": place_name(l.ar_name, l.en_name)},
            "bus": {"plate": bus.plate_number, "bus_type": bus.bus_type.value,
                    "seats": bus.capacity, "driver_name": person_name(drv.full_name, getattr(drv, "name_ar", None)) if drv else "",
                    "driver_phone": drv.phone_number if drv else ""} if bus else None,
            "stops": len(l.stops), "first_pickup": hhmm(first_pickup_time(l)),
            "subscribers": subscribers, "reserved": reserved, "seats_free": free,
            "seats": l.total_seats,
            "buses_count": int(await session.scalar(select(func.count()).select_from(LineAssignment).where(
                LineAssignment.line_id == l.id, LineAssignment.is_active.is_(True))) or 0),
        })
    return {
        "items": items,
        "totals": {
            "lines": len(items),
            "seats": sum(l.total_seats for l in lines),
            "subscribers": total_subscribers,
            "seats_free": total_seats_free,
        },
    }


async def admin_buses(session: AsyncSession) -> dict[str, Any]:
    today = cairo_today()
    buses = list((await session.scalars(select(Bus).where(Bus.is_active.is_(True)).order_by(Bus.bus_code))).all())
    assigned_driver_ids = {r[0] for r in (await session.execute(
        select(LineAssignment.driver_id).where(LineAssignment.is_active.is_(True), LineAssignment.driver_id.is_not(None))
    )).all()}
    spare_drivers = list((await session.scalars(select(Driver).where(
        Driver.is_active.is_(True), Driver.id.not_in(assigned_driver_ids)
    ).order_by(Driver.full_name))).all())
    items = []
    trips_out = []
    on_line = spare = seats = 0
    for bus in buses:
        seats += bus.capacity
        trip = await session.scalar(select(Trip).where(Trip.bus_id == bus.id, Trip.service_date == today).order_by(Trip.departure_time).limit(1))
        assignment = await session.scalar(select(LineAssignment).where(LineAssignment.bus_id == bus.id, LineAssignment.is_active.is_(True)).limit(1))
        line = await session.get(Line, assignment.line_id) if assignment else None
        driver = await session.get(Driver, bus.default_driver_id) if bus.default_driver_id else None
        replacement = await session.scalar(select(TripReplacement).where(TripReplacement.new_bus_id == bus.id).join(
            Trip, Trip.id == TripReplacement.trip_id
        ).where(Trip.service_date == today).limit(1))
        covering = await session.get(Line, trip.line_id) if replacement and trip else None
        event = None
        events = list((await session.scalars(select(BusEventRequest).where(
            BusEventRequest.event_date == today, BusEventRequest.status == EventRequestStatus.confirmed
        ))).all())
        for candidate in events:
            if str(bus.id) in (candidate.company_reply_bus_ids or []):
                event = {"event_id": str(candidate.id), "title": candidate.title}
                break
        works_a_line = bool(trip) or (line is not None and line.is_active)
        status = "replacement" if replacement else "on_line" if works_a_line else "spare"
        if line is not None and not line.is_active:
            line = None
        spare += status == "spare"
        on_line += status == "on_line"
        driver_out = ({"driver_id": str(driver.id), "name": person_name(driver.name_en or driver.full_name, getattr(driver, "name_ar", None)),
            "name_ar": driver.name_ar or driver.full_name, "name_en": driver.name_en or driver.full_name,
            "phone": driver.phone_number, "license_number": driver.license_number,
            "license_expires_on": driver.license_expires_on,
            "license_state": "missing" if not driver.license_expires_on else "expired" if driver.license_expires_on < today else
                "expiring" if (driver.license_expires_on - today).days <= 30 else "ok",
            "updated_by_company_at": driver.updated_by_company_at} if driver else None)
        items.append({"bus_id":str(bus.id),"plate":bus.plate_number,"bus_type":bus.bus_type.value,"seats":bus.capacity,
            "driver_name":person_name(driver.full_name, getattr(driver, "name_ar", None)) if driver else "","driver_phone":driver.phone_number if driver else "",
            "driver":driver_out,"line":{"line_id":str(line.id),"code":line.code,"name":place_name(line.ar_name, line.en_name)} if line else None,
            "today":status,"covering_line":{"line_id":str(covering.id),"code":covering.code,"name":place_name(covering.ar_name, covering.en_name)} if covering else None,
            "event_today":event})
        if trip:
            trips_out.append({"line_id":str(trip.line_id),"trip_id":str(trip.id)})
    def spare_out(driver: Driver) -> dict[str, Any]:
        state = "missing" if not driver.license_expires_on else "expired" if driver.license_expires_on < today else "expiring" if (driver.license_expires_on-today).days <= 30 else "ok"
        return {"driver_id":str(driver.id),"name": person_name(driver.name_en or driver.full_name, getattr(driver, "name_ar", None)),"name_ar":driver.name_ar or driver.full_name,
            "name_en":driver.name_en or driver.full_name,"phone":driver.phone_number,"license_number":driver.license_number,
            "license_expires_on":driver.license_expires_on,"license_state":state,"updated_by_company_at":driver.updated_by_company_at}
    return {"items":items,"spare_drivers":[spare_out(d) for d in spare_drivers],
        "counts":{"total":len(buses),"on_line":int(on_line),"spare":int(spare),"seats":seats},"trips":trips_out}


async def admin_line_detail(session: AsyncSession, line_id: uuid.UUID) -> dict[str, Any]:
    line = await _get_line(session, line_id)
    today = cairo_today()
    trip = await session.scalar(
        select(Trip)
        .where(Trip.line_id == line.id, Trip.service_date == today, Trip.direction == TripDirection.outbound)
        .limit(1)
    )
    stops = {s.id: s for s in line.stops}
    sub_rows = (await session.execute(text(
        "SELECT student_id, stop_id FROM subscriptions WHERE line_id=:line_id "
        "AND status IN ('reserved','payment_review','active') ORDER BY created_at"
    ), {"line_id": line.id})).all()
    used = len(sub_rows)
    stop_counts: dict[uuid.UUID, int] = {}
    students = []
    for row in sub_rows:
        sid = as_uuid(row.student_id)
        stop = stops.get(as_uuid(row.stop_id)) if row.stop_id else None
        if stop:
            stop_counts[stop.id] = stop_counts.get(stop.id, 0) + 1
        name, identifier = await student_display(session, sid)
        students.append({"student_id":str(sid),"identifier":identifier,"name":name,
            "stop_order":stop.stop_order if stop else 1,"stop_name":place_name(stop.ar_name, stop.en_name) if stop else "",
            "pickup_time":hhmm(stop.pickup_time) if stop else None})
    a = await session.scalar(select(LineAssignment).where(LineAssignment.line_id == line.id, LineAssignment.is_active.is_(True)).limit(1))
    bus = await session.get(Bus, a.bus_id) if a else None
    driver = await session.get(Driver, a.driver_id) if a and a.driver_id else None
    active_subscribers = int((await session.scalar(text(
        "SELECT COUNT(*) FROM subscriptions WHERE line_id=:l AND status='active'"), {"l": line.id})) or 0)
    reserved = int((await session.scalar(text(
        "SELECT COUNT(*) FROM subscriptions WHERE line_id=:l AND status IN ('reserved','payment_review')"), {"l": line.id})) or 0)
    return {
        "line":{"line_id":str(line.id),"code":line.code,"name":place_name(line.ar_name, line.en_name)},
        "bus":{"plate":bus.plate_number,"bus_type":bus.bus_type.value,"seats":bus.capacity,
            "driver_name":person_name(driver.full_name, getattr(driver, "name_ar", None)) if driver else "","driver_phone":driver.phone_number if driver else ""} if bus else None,
        "stops":len(line.stops),"first_pickup":hhmm(first_pickup_time(line)),"subscribers":active_subscribers,
        "reserved":reserved,"seats_free":max(line.total_seats-used,0),"seats":line.total_seats,
        "stops_list":[{"order":s.stop_order,"name":place_name(s.ar_name, s.en_name),"pickup_time":hhmm(s.pickup_time),
            "subscribers":stop_counts.get(s.id,0),"stop_id":str(s.id),
            "location":{"lat":s.lat,"lng":s.lng} if s.lat is not None and s.lng is not None else None} for s in line.stops],
        "students":students,"today_trip_id":str(trip.id) if trip else None,
    }


async def _merge_rows(session: AsyncSession, body: LineMergeIn):
    if body.from_line_id == body.into_line_id:
        raise err(422, "SAME_LINE")
    source = await _get_line(session, body.from_line_id)
    target = await _get_line(session, body.into_line_id)
    if not source.is_active or not target.is_active:
        raise err(404, "LINE_NOT_FOUND")
    if body.mode == "partial" and not body.stop_orders:
        raise err(422, "NO_STOPS_CHOSEN")
    rows = (await session.execute(text(
        "SELECT id, student_id, stop_id, status FROM subscriptions WHERE line_id=:line_id "
        "AND status IN ('reserved','payment_review','active') ORDER BY created_at"
    ), {"line_id": source.id})).all()
    stop_by_id = {s.id:s for s in source.stops}
    selected = set(body.stop_orders or [])
    moving = [r for r in rows if body.mode == "full" or (r.stop_id and stop_by_id.get(as_uuid(r.stop_id)) and
              stop_by_id[as_uuid(r.stop_id)].stop_order in selected)]
    destination_count = int((await session.scalar(text(
        "SELECT COUNT(*) FROM subscriptions WHERE line_id=:line_id "
        "AND status IN ('reserved','payment_review','active')"
    ), {"line_id":target.id})) or 0)
    by_stop: dict[uuid.UUID, int] = {}
    for row in moving:
        if row.stop_id:
            sid=as_uuid(row.stop_id); by_stop[sid]=by_stop.get(sid,0)+1
    chosen_stops=[s for s in source.stops if body.mode == "full" or s.stop_order in selected]
    if body.mode == "partial" and any(order not in {s.stop_order for s in source.stops} for order in selected):
        raise err(422, "STOP_NOT_ON_LINE")
    move_count=len(moving)
    after=destination_count+move_count
    return source,target,rows,moving,by_stop,chosen_stops,destination_count,after


async def preview_line_merge(session: AsyncSession, body: LineMergeIn) -> dict[str, Any]:
    source,target,rows,moving,by_stop,chosen_stops,destination_count,after=await _merge_rows(session,body)
    return {"moving_students":len(moving),"into_seats":target.total_seats,
        "into_subscribers_after":after,"fits":after<=target.total_seats,
        "stops_moving":[{"order":s.stop_order,"name":place_name(s.ar_name, s.en_name),"pickup_time":hhmm(s.pickup_time),
            "students":by_stop.get(s.id,0)} for s in chosen_stops]}


async def merge_lines(session: AsyncSession, user: Account, body: LineMergeIn) -> dict[str, Any]:
    source,target,rows,moving,by_stop,chosen_stops,destination_count,after=await _merge_rows(session,body)
    if after>target.total_seats:
        raise err(422,"NOT_ENOUGH_SEATS")
    # Preserve historical source stops and clone only the mapping needed by transferred subscriptions.
    stop_map: dict[uuid.UUID, uuid.UUID] = {}
    max_order=max((s.stop_order for s in target.stops),default=0)
    for old_stop in chosen_stops:
        mapped=next((s for s in target.stops if s.ar_name.strip().casefold()==old_stop.ar_name.strip().casefold()),None)
        if mapped is None:
            max_order+=1
            mapped=Stop(line_id=target.id,ar_name=place_name(old_stop.ar_name, old_stop.en_name),en_name=old_stop.en_name,
                stop_order=max_order,pickup_time=old_stop.pickup_time,lat=old_stop.lat,lng=old_stop.lng,note=old_stop.note)
            session.add(mapped); await session.flush()
            target.stops.append(mapped)
        stop_map[old_stop.id]=mapped.id
    # The merged stops join the route by their pickup time, not at its end.
    ordered=sorted(target.stops,key=lambda st:(st.pickup_time or time(23,59),st.stop_order))
    for i,st in enumerate(ordered):
        st.stop_order=10_000+i
    await session.flush()
    for i,st in enumerate(ordered):
        st.stop_order=i+1
    await session.flush()
    for row in moving:
        old_id=as_uuid(row.stop_id) if row.stop_id else None
        new_id=stop_map.get(old_id) if old_id else None
        await session.execute(text(
            "UPDATE subscriptions SET line_id=:target, stop_id=:stop "
            "WHERE id=:subscription_id"
        ),{"target":target.id,"stop":new_id,"subscription_id":as_uuid(row.id)})
        rider=as_uuid(row.student_id)
        note=f"نُقل اشتراكك من خط {source.code} إلى خط {target.code} بعد دمج الخطين."
        add_notification(session,rider,"line_changed","تغيّر خط حافلتك",note,"card")
        for guardian_id in await guardians_of(session,rider):
            add_notification(session,guardian_id,"line_changed","تغيّر خط حافلة ابنك",note,"child_day",str(rider))
    remaining=int((await session.scalar(text(
        "SELECT COUNT(*) FROM subscriptions WHERE line_id=:line_id AND status IN ('reserved','payment_review','active')"
    ),{"line_id":source.id})) or 0)
    deleted=remaining==0
    if deleted:
        source.is_active=False
        assignments=(await session.scalars(select(LineAssignment).where(LineAssignment.line_id==source.id,LineAssignment.is_active.is_(True)))).all()
        for assignment in assignments:
            assignment.is_active=False
            assignment.ends_on=cairo_today()
    from app.common.audit import write_audit
    await write_audit(session,actor_id=as_uuid(user.id),action="lines_merged",area="operations",
        target=source.code,detail=f"into={target.code}; moved={len(moving)}")
    await session.commit()
    return {"into_line":await admin_line_detail(session,target.id),"from_line_deleted":deleted,"moved_students":len(moving)}


async def delete_line(session: AsyncSession, user: Account, line_id: uuid.UUID) -> dict[str, Any]:
    line=await _get_line(session,line_id)
    active=int((await session.scalar(text(
        "SELECT COUNT(*) FROM subscriptions WHERE line_id=:line_id AND status IN ('reserved','payment_review','active')"
    ),{"line_id":line.id})) or 0)
    if active:
        current_lines = await admin_lines(session)
        raise HTTPException(status_code=409,detail={"code":"LINE_HAS_SUBSCRIBERS",
            "message":"Active subscriptions remain on this line","lines":current_lines["items"]})
    line.is_active=False
    for assignment in (await session.scalars(select(LineAssignment).where(LineAssignment.line_id==line.id,LineAssignment.is_active.is_(True)))).all():
        assignment.is_active=False; assignment.ends_on=cairo_today()
    from app.common.audit import write_audit
    await write_audit(session,actor_id=as_uuid(user.id),action="line_deleted",area="operations",target=line.code)
    await session.commit()
    return await admin_lines(session)


EMPTY_COUNTS = {"total": 0, "waiting": 0, "boarded": 0, "checked_out": 0, "not_going": 0, "suspended": 0, "absent": 0}


async def _planned_riders(session: AsyncSession, line_id: uuid.UUID, d: date) -> list[dict[str, Any]]:
    """A coming day's roster, worked out without creating the trip: today's subscribers of the line,
    marked not going where they already said they won't ride that day."""
    stop_rows = (await session.scalars(select(Stop).where(Stop.line_id == line_id))).all()
    stops = {s.id: s for s in stop_rows}
    away = {
        a.student_id: a
        for a in (
            await session.scalars(
                select(Absence).where(Absence.service_date == d, Absence.status == AbsenceStatus.active)
            )
        ).all()
    }
    out = []
    for sub in await active_subscribers(session, line_id):
        sid = as_uuid(sub.student_id)
        stop = stops.get(as_uuid(sub.stop_id)) if sub.stop_id else None
        ab = away.get(sid)
        name, ident = await student_display(session, sid)
        out.append({
            "student_id": str(sid),
            "name": name,
            "identifier": ident,
            "stop_order": stop.stop_order if stop else None,
            "stop_name": place_name(stop.ar_name, stop.en_name) if stop else None,
            "pickup_time": hhmm(stop.pickup_time) if stop else None,
            "state": (RiderState.not_going if ab else RiderState.waiting).value,
            "boarded_at": None,
            "checked_out_at": None,
            "checkout_reason": None,
            "checkout_note": None,
            "scan_method": None,
            "not_going_reason": ab.reason.value if ab else None,
        })
    out.sort(key=lambda r: r["stop_order"] if r["stop_order"] is not None else 10_000)
    return out


async def admin_attendance(session: AsyncSession, line_id: uuid.UUID, d: Optional[date], lang: str = "ar") -> dict[str, Any]:
    """One line's morning trip on one day (contract: ops.attendance). Without a date: today."""
    d = d or cairo_today()
    if d > cairo_today() + timedelta(days=ABSENCE_HORIZON_DAYS) or d < cairo_today() - timedelta(days=31):
        raise err(422, "DATE_INVALID")
    line = await _get_line(session, line_id)
    base = {"date": d, "line": line_summary(lang, line)}
    if not is_service_day(d):
        return {**base, "is_service_day": False, "trip_status": None, "counts": dict(EMPTY_COUNTS), "riders": []}
    if d > cairo_today():
        riders = await _planned_riders(session, line_id, d)
        counts = dict(EMPTY_COUNTS)
        for r in riders:
            counts[r["state"]] += 1
        counts["total"] = len(riders)
        return {**base, "is_service_day": True, "trip_status": "not_started", "counts": counts, "riders": riders}
    if d == cairo_today():
        await ensure_trips_for_date(session, d)
    trips = (await session.scalars(
        select(Trip).where(Trip.line_id == line_id, Trip.service_date == d, Trip.direction == TripDirection.outbound)
        .order_by(Trip.created_at)
    )).all()
    if not trips:
        return {**base, "is_service_day": True, "trip_status": None, "counts": dict(EMPTY_COUNTS), "riders": []}
    # A line with several buses: one list for the whole line, every bus's riders together.
    counts = dict(EMPTY_COUNTS)
    riders: list[dict[str, Any]] = []
    for trip in trips:
        for key, value in (await _counts(session, trip.id)).items():
            counts[key] = counts.get(key, 0) + value
        riders.extend(await riders_of_trip(session, trip))
    states = {t.status for t in trips}
    status = (TripStatus.in_progress if TripStatus.in_progress in states
              else TripStatus.ended if states == {TripStatus.ended}
              else TripStatus.in_progress if TripStatus.ended in states
              else TripStatus.not_started)
    return {
        **base,
        "is_service_day": True,
        "trip_status": status.value,
        "counts": counts,
        "riders": riders,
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
                ar_name=place_name(s.ar_name, s.en_name),
                en_name=s.en_name,
                stop_order=s.order,
                pickup_time=time(h, m) if h is not None else None,
                lat=s.lat,
                lng=s.lng,
                note=s.note,
            )
        )


def _hm(value: Optional[str]) -> Optional[time]:
    return time(*map(int, value.split(":"))) if value else None


async def create_line(session: AsyncSession, user: Account, body: LineCreate) -> dict[str, Any]:
    """A line is its name, stops, times and the seats the office opens. Buses come later, once
    bookings show how many are needed; the old form may still send one bus with its driver."""
    if await session.scalar(select(Line.id).where(Line.code == body.code)):
        raise err(409, "CONFLICT", "line code already exists")
    if body.plate and await session.scalar(select(Bus.id).where(Bus.plate_number == body.plate)):
        raise err(409, "CONFLICT", "bus plate already exists")
    from app.modules.subscriptions.router import Term

    term = await session.scalar(select(Term).where(Term.is_current.is_(True)).limit(1))
    price = (term.fee_piasters if term and term.fee_piasters is not None else None) or (
        await session.scalar(select(Line.price_piasters).where(Line.is_active.is_(True)).limit(1))
    ) or 1_500_000
    stops = [
        Stop(
            ar_name=place_name(stop.ar_name, stop.en_name),
            en_name=stop.en_name,
            stop_order=index,
            pickup_time=_hm(stop.pickup_time),
        )
        for index, stop in enumerate(body.stops, start=1)
    ]
    bus = driver = None
    if body.bus_type and body.plate and body.driver:
        driver = Driver(
            full_name=body.driver.name_ar,
            name_ar=body.driver.name_ar,
            name_en=body.driver.name_en,
            phone_number=body.driver.phone,
            # The line form does not collect license details. Keep the driver pending
            # until the company supplies them; never invent legal-document values.
            license_number=None,
            license_expires_on=None,
        )
        session.add(driver)
        await session.flush()
        bus = Bus(
            plate_number=body.plate,
            bus_code=f"LINE-{body.code}",
            bus_type=body.bus_type,
            capacity=SEATS_BY_BUS_TYPE[body.bus_type.value],
            owner=BusOwner.abu_el_hol,
            default_driver_id=driver.id,
        )
        session.add(bus)
    line = Line(
        code=body.code,
        ar_name=place_name(body.ar_name, body.en_name),
        en_name=body.en_name,
        price_piasters=int(price),
        bus_type=body.bus_type,
        total_seats=body.total_seats if body.total_seats is not None else (bus.capacity if bus else 0),
        morning_departure_time=_hm(body.morning_departure_time),
        return_departure_time=_hm(body.return_departure_time),
        stops=stops,
    )
    session.add(line)
    await session.flush()
    if bus:
        session.add(LineAssignment(line_id=line.id, bus_id=bus.id, driver_id=driver.id, starts_on=cairo_today()))
    record_audit(as_uuid(user.id), "line_created", "operations", body.code)
    await session.commit()
    return await admin_line_detail(session, line.id)


async def update_line(session: AsyncSession, user: Account, line_id: uuid.UUID, body: LineUpdate) -> dict[str, Any]:
    line = await _get_line(session, line_id)
    data = body.model_dump(exclude_unset=True)
    stops = data.pop("stops", None)
    stop_times = data.pop("stop_times", None)
    if "total_seats" in data and data["total_seats"] is not None:
        booked = (await seats_used_by_line(session, [line.id])).get(line.id, 0)
        if data["total_seats"] < booked:
            raise HTTPException(status_code=422, detail={
                "code": "SEATS_BELOW_BOOKED", "booked": booked,
                "message": f"{booked} seats are already booked on this line",
            })
    for key in ("morning_departure_time", "return_departure_time"):
        if key in data:
            data[key] = _hm(data[key])
    for k, v in data.items():
        setattr(line, k, v)
    if stops is not None:
        await _replace_stops(session, line, body.stops or [])
    if stop_times:
        by_id = {s.id: s for s in line.stops}
        for item in stop_times:
            stop = by_id.get(as_uuid(item["stop_id"]))
            if not stop:
                raise err(422, "STOP_NOT_ON_LINE")
            stop.pickup_time = _hm(item["pickup_time"])
    record_audit(as_uuid(user.id), "line_updated", "operations", line.code)
    await session.commit()
    return await line_detail(session, user, line.id, "ar")


async def set_return_time(session: AsyncSession, user: Account, body: ReturnTimeIn, lang: str = "ar") -> dict[str, Any]:
    h, m = (int(x) for x in body.return_departure_time.split(":"))
    if not (0 <= h <= 23 and 0 <= m <= 59):
        raise err(422, "RETURN_TIME_OUT_OF_RANGE", "Return time must be between 12:00 and 20:00")
    t = time(h, m)
    if not (RETURN_TIME_MIN <= t <= RETURN_TIME_MAX):
        raise err(422, "RETURN_TIME_OUT_OF_RANGE", "Return time must be between 12:00 and 20:00")
    q = select(Line).where(Line.is_active.is_(True))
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
    return await timetable(session, lang)


def line_code_key(code: str) -> tuple:
    """University line numbers sort as numbers: 1-1, 1-2, 2, ... 14-1, 14-2, ... 23."""
    # (0, n) for numbers and (1, text) for anything else, so a code like "QA1" never compares an int with a str.
    return tuple((0, int(part), "") if part.isdigit() else (1, 0, part) for part in code.replace("-", " ").split())


async def timetable(session: AsyncSession, lang: str = "ar") -> dict[str, Any]:
    """Every active line's day (contract: admin.timetable.get)."""
    lines = (await session.scalars(
        select(Line).options(selectinload(Line.stops)).where(Line.is_active.is_(True))
    )).all()
    lines = sorted(lines, key=lambda l: line_code_key(l.code))
    return {
        "default_return_time": hhmm(DEFAULT_RETURN_TIME),
        "items": [
            {
                "line": line_summary(lang, l),
                "stop_count": len(l.stops),
                "first_pickup_time": hhmm(first_pickup_time(l)),
                "campus_arrival": {"from": hhmm(l.arrival_campus_from), "to": hhmm(l.arrival_campus_to)},
                "return_departure_time": hhmm(l.return_departure_time or DEFAULT_RETURN_TIME),
                # Who changed it is not stored yet: the audit log has it. null while it is the default.
                "changed_by_name": None,
                "changed_at": l.updated_at if l.return_departure_time else None,
            }
            for l in lines
        ],
    }


def fleet_driver_out(driver: Driver, today: date) -> dict[str, Any]:
    expiry = driver.license_expires_on
    state = "missing" if not expiry else "expired" if expiry < today else "expiring" if (expiry - today).days <= 30 else "ok"
    return {"driver_id": str(driver.id), "name": person_name(driver.name_en or driver.full_name, getattr(driver, "name_ar", None)),
        "name_ar": driver.name_ar or driver.full_name, "name_en": driver.name_en or driver.full_name,
        "phone": driver.phone_number, "license_number": driver.license_number,
        "license_expires_on": expiry, "license_state": state,
        "updated_by_company_at": driver.updated_by_company_at}


async def replacement_options(session: AsyncSession, trip_id: uuid.UUID, lang: str = "ar") -> dict[str, Any]:
    """The trip's bus and driver now, and who is free at the garage (contract: emergencies.replacementOptions)."""
    trip = await _trip_or_404(session, trip_id)
    today = cairo_today()
    busy_bus = set((await session.scalars(select(Trip.bus_id).where(
        Trip.service_date == trip.service_date, Trip.status != TripStatus.ended
    ))).all())
    busy_drv = set((await session.scalars(select(Trip.driver_id).where(
        Trip.service_date == trip.service_date, Trip.status != TripStatus.ended, Trip.driver_id.is_not(None)
    ))).all())
    fleet = await admin_buses(session)
    by_bus = {item["bus_id"]: item for item in fleet["items"]}
    line = await session.get(Line, trip.line_id)
    bus_item = by_bus.get(str(trip.bus_id))
    if bus_item is None:
        raise err(409, "BUS_NOT_AVAILABLE", "The trip's bus is no longer active")
    driver_id = trip.driver_id
    if driver_id is None:
        cur_bus = await session.get(Bus, trip.bus_id)
        driver_id = cur_bus.default_driver_id if cur_bus else None
    cur_drv = await session.get(Driver, driver_id) if driver_id else None
    if cur_drv is None:
        raise err(409, "NO_DRIVER_ON_TRIP", "The trip has no driver")
    counts = await _counts(session, trip.id)
    buses = [
        item for item in fleet["items"]
        if uuid.UUID(item["bus_id"]) not in busy_bus and item["today"] == "spare" and item["driver"]
        and uuid.UUID(item["driver"]["driver_id"]) not in busy_drv
    ]
    drivers = [d for d in fleet["spare_drivers"] if uuid.UUID(d["driver_id"]) not in busy_drv]
    return {
        "trip_id": str(trip.id),
        "line": line_summary(lang, line),
        "bus": bus_item,
        "driver": fleet_driver_out(cur_drv, today),
        "riders": counts["total"] - counts["not_going"],
        "buses": buses,
        "drivers": drivers,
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
    line = await session.get(Line, trip.line_id)
    code = getattr(line, "code", "") or ""
    if trip.driver_id and trip.driver_id != new_driver_id:
        old = await session.get(Driver, trip.driver_id)
        add_notification(session, getattr(old, "user_id", None), "crew_assignment", "تم إرسال بديل",
                         f"أرسل مكتب النقل سائقًا بديلًا لرحلة خط {code} اليوم.", "home")
    if new_driver_id and new_driver_id != trip.driver_id:
        new = await session.get(Driver, new_driver_id)
        add_notification(session, getattr(new, "user_id", None), "crew_assignment", "كُلّفت برحلة",
                         f"كلفك مكتب النقل برحلة خط {code} اليوم بدلًا من السائق الأصلي.", "home")
    trip.bus_id, trip.driver_id = new_bus_id, new_driver_id
    record_audit(as_uuid(user.id), "replacement_sent", "emergencies", str(trip.id), body.reason.value)
    await session.commit()
    emit_event("trip.status", {"trip_id": str(trip.id), "status": "replaced"})
    bus = await session.get(Bus, new_bus_id)
    drv = await session.get(Driver, new_driver_id) if new_driver_id else None
    return {
        "replacement_id": str(rep.id),
        "bus": {"bus_id": str(bus.id), "plate": bus.plate_number, "bus_type": bus.bus_type.value},
        "driver": {"driver_id": str(drv.id), "name": person_name(drv.full_name, getattr(drv, "name_ar", None)), "phone": drv.phone_number} if drv else None,
        "reason": rep.reason.value,
        "note": rep.note,
        "sos_id": str(rep.sos_id) if rep.sos_id else None,
        "by_name": person_name(user.name, getattr(user, "name_ar", None)),
        "at": rep.created_at,
    }


# ---- Bus Company Portal (Abu El Hol) ----
async def bus_company_fleet(session: AsyncSession, company_account_id: uuid.UUID | None = None) -> dict[str, Any]:
    data = await admin_buses(session)
    abu_bus_ids = set((await session.scalars(select(Bus.id).where(
        Bus.is_active.is_(True), Bus.owner == BusOwner.abu_el_hol
    ))).all())
    items = [item for item in data["items"] if uuid.UUID(item["bus_id"]) in abu_bus_ids]
    drivers_q = select(Driver).where(Driver.is_active.is_(True))
    if company_account_id is not None:
        drivers_q = drivers_q.where(Driver.company_account_id == company_account_id)
    company_drivers = list((await session.scalars(drivers_q.order_by(Driver.full_name))).all())
    assigned = {uuid.UUID(item["driver"]["driver_id"]) for item in items if item["driver"]}
    spare_drivers = [d for d in company_drivers if d.id not in assigned]
    online = sum(item["today"] in ("on_line", "replacement") for item in items)
    spare = sum(item["today"] == "spare" for item in items)
    today = cairo_today()
    def driver_out(driver: Driver) -> dict[str, Any]:
        expiry = driver.license_expires_on
        state = "missing" if not expiry else "expired" if expiry < today else "expiring" if (expiry - today).days <= 30 else "ok"
        return {"driver_id":str(driver.id),"name": person_name(driver.name_en or driver.full_name, getattr(driver, "name_ar", None)),
            "name_ar":driver.name_ar or driver.full_name,"name_en":driver.name_en or driver.full_name,
            "phone":driver.phone_number,"license_number":driver.license_number,"license_expires_on":expiry,
            "license_state":state,"updated_by_company_at":driver.updated_by_company_at}
    for item in items:
        driver_id = item["driver"]["driver_id"] if item["driver"] else None
        driver = await session.get(Driver, uuid.UUID(driver_id)) if driver_id else None
        item["driver"] = driver_out(driver) if driver else None
    return {"items":items,"spare_drivers":[driver_out(d) for d in spare_drivers],
        "counts":{"total":len(items),"on_line":int(online),"spare":int(spare),"seats":sum(i["seats"] for i in items)}}


async def _event_out(session: AsyncSession, e: BusEventRequest, viewer_role: str) -> dict[str, Any]:
    allowed = ["confirm", "decline"] if (viewer_role == "bus_company" and e.status == EventRequestStatus.waiting_company) else []
    requester = await session.get(Account, e.requested_by_user_id)
    reply_author = await session.get(Account, e.company_reply_by) if e.company_reply_by else None
    cancel_author = await session.get(Account, e.cancelled_by) if e.cancelled_by else None
    reply_buses = []
    for raw_id in e.company_reply_bus_ids or []:
        try:
            bid = as_uuid(raw_id)
        except (TypeError, ValueError):
            continue
        bus = await session.get(Bus, bid)
        if not bus:
            continue
        driver = await session.get(Driver, bus.default_driver_id) if bus.default_driver_id else None
        reply_buses.append({"bus_id":str(bus.id),"plate":bus.plate_number,"bus_type":bus.bus_type.value,
            "seats":bus.capacity,"driver_name":person_name(driver.full_name, getattr(driver, "name_ar", None)) if driver else "",
            "driver_phone":driver.phone_number if driver else ""})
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
        "is_past": e.event_date < cairo_today(),
        "requested_by_name": person_name(requester.name, getattr(requester, "name_ar", None)) if requester else "",
        "created_at": e.created_at,
        "company_reply": (
            {
                "buses": reply_buses,
                "note": e.company_reply_note,
                "by_name": person_name(reply_author.name, getattr(reply_author, "name_ar", None)) if reply_author else "",
                "at": e.company_reply_at,
            }
            if e.company_reply_at
            else None
        ),
        "cancellation":{"reason":e.cancellation_reason or "","by_name":person_name(cancel_author.name, getattr(cancel_author, "name_ar", None)) if cancel_author else "",
            "at":e.cancelled_at} if e.cancelled_at else None,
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
    counts_rows = (await session.execute(select(BusEventRequest.status, func.count()).group_by(BusEventRequest.status))).all()
    counts = {status.value: count for status, count in counts_rows}
    return {"items": [await _event_out(session, r, viewer_role) for r in rows], "total": total or 0,
        "counts": {status.value: counts.get(status.value, 0) for status in EventRequestStatus}}


async def bus_company_request_detail(session: AsyncSession, viewer_role: str, event_id: uuid.UUID) -> dict[str, Any]:
    e = await session.get(BusEventRequest, event_id)
    if not e:
        raise err(404, "NOT_FOUND", "Event request not found")
    # The company's buses with no other event that day (a line bus still runs its line).
    taken: set[str] = set()
    others = (await session.scalars(select(BusEventRequest).where(
        BusEventRequest.event_date == e.event_date, BusEventRequest.id != e.id,
        BusEventRequest.status == EventRequestStatus.confirmed,
    ))).all()
    for other in others:
        taken.update(str(x) for x in (other.company_reply_bus_ids or []))
    buses = (
        await session.scalars(select(Bus).where(Bus.is_active.is_(True), Bus.owner == BusOwner.abu_el_hol)
            .order_by(Bus.is_spare.desc(), Bus.bus_code))
    ).all()
    available = []
    for b in buses:
        if str(b.id) in taken:
            continue
        driver = await session.get(Driver, b.default_driver_id) if b.default_driver_id else None
        assignment = await session.scalar(select(LineAssignment).where(
            LineAssignment.bus_id == b.id, LineAssignment.is_active.is_(True)).limit(1))
        line = await session.get(Line, assignment.line_id) if assignment else None
        available.append({
            "bus_id": str(b.id),
            "plate": b.plate_number,
            "bus_type": b.bus_type.value,
            "seats": b.capacity,
            "driver_name": (driver.name_ar or driver.full_name) if driver else "",
            "driver_phone": driver.phone_number if driver else "",
            "line": {"line_id": str(line.id), "code": line.code, "name": place_name(line.ar_name, line.en_name)} if line else None,
        })
    return {"event": await _event_out(session, e, viewer_role), "available_buses": available}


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
    return await _event_out(session, e, user.role)
