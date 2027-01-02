"""Bookings decide buses (Ahmed, 2 Jan 2027).

The transport office opens seats per line, students book a stop, and the office then picks the
buses: how many of each type, which stops each bus serves, and its driver and supervisors.
This module places every booked student on one bus of their line, keeps each day's trips and
rosters in step with that, and runs the term's bus request with Abu El Hol.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, time
from itertools import product
from typing import Any, Optional

from fastapi import HTTPException
from sqlalchemy import or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.common.i18n import person_name
from app.modules.auth.models import Account
from app.modules.operations.models import (
    Bus,
    BusOwner,
    BusType,
    Driver,
    FleetRequest,
    FleetRequestStatus,
    FleetUnit,
    FleetUnitStatus,
    Line,
    LineAssignment,
    RiderState,
    Stop,
    Trip,
    TripDelay,
    TripReplacement,
    TripRider,
    TripStatus,
    cairo_today,
    utcnow,
)

LIVE_STATUSES = ("reserved", "payment_review", "active")
# Bus sizes the planner mixes, largest first (Ahmed: big buses and Hiace; Coaster is 21 seats).
PLAN_TYPES = ("large_bus", "midibus", "coaster", "minibus")


def err(status: int, code: str, message: str = "", **extra: Any) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "message": message or code, **extra})


def _uuid(value: Any) -> Optional[uuid.UUID]:
    if value is None:
        return None
    return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))


def _ids(values: Any) -> list[str]:
    return [str(v) for v in (values or [])]


def seats_of(bus_type: str) -> int:
    from app.modules.operations.service import SEATS_BY_BUS_TYPE

    return SEATS_BY_BUS_TYPE[bus_type]


# ---- Term settings -----------------------------------------------------------------------------
async def current_term(session: AsyncSession):
    from app.modules.subscriptions.router import Term

    term = await session.scalar(select(Term).where(Term.is_current.is_(True)).limit(1))
    if not term:
        raise err(409, "NO_CURRENT_TERM", "No current term is configured")
    return term


async def bus_details_visible(session: AsyncSession) -> tuple[bool, Optional[date]]:
    """Students see their bus, driver and plate only from the day the university set."""
    from app.modules.subscriptions.router import Term

    term = await session.scalar(select(Term).where(Term.is_current.is_(True)).limit(1))
    reveal = term.bus_details_from if term else None
    return (reveal is None or cairo_today() >= reveal), reveal


async def term_settings(session: AsyncSession) -> dict[str, Any]:
    term = await current_term(session)
    fee = term.fee_piasters
    if fee is None:
        fee = await session.scalar(select(Line.price_piasters).where(Line.is_active.is_(True)).limit(1)) or 1_500_000
    visible, reveal = await bus_details_visible(session)
    return {
        "term_id": str(term.id),
        "name": term.name,
        "starts_on": term.starts_on,
        "ends_on": term.ends_on,
        "fee_piasters": int(fee),
        "bus_details_from": reveal,
        "bus_details_visible": visible,
    }


async def update_term_settings(session: AsyncSession, user: Account, data: dict[str, Any]) -> dict[str, Any]:
    from app.common.audit import write_audit

    term = await current_term(session)
    if "fee_piasters" in data and data["fee_piasters"] is not None:
        fee = int(data["fee_piasters"])
        term.fee_piasters = fee
        # One fee for every line this term; bookings already made keep the price they were made at.
        await session.execute(text("UPDATE lines SET price_piasters = :p WHERE is_active"), {"p": fee})
    if "bus_details_from" in data:
        term.bus_details_from = data["bus_details_from"]
    await write_audit(session, actor_id=_uuid(user.id), action="term_settings_changed", area="operations",
                      target=term.name, detail=str({k: str(v) for k, v in data.items()}))
    await session.commit()
    return await term_settings(session)


# ---- Placement: which bus each booked student rides --------------------------------------------
async def line_assignments(session: AsyncSession, line_id: uuid.UUID) -> list[LineAssignment]:
    return list((await session.scalars(
        select(LineAssignment)
        .where(LineAssignment.line_id == line_id, LineAssignment.is_active.is_(True))
        .order_by(LineAssignment.created_at, LineAssignment.id)
    )).all())


async def placements(session: AsyncSession, line_id: uuid.UUID) -> list[dict[str, Any]]:
    """Every live booking of the line with the bus it rides.

    A student the office placed by hand keeps that bus. Everyone else goes, in booking order, to
    the first bus that serves their stop and still has a seat; a stop two buses share fills the
    first bus, then the next. A bus with no stop list serves every stop. When every bus for the
    stop is full the student still gets one (the office sees it as over capacity)."""
    buses = await line_assignments(session, line_id)
    rows = (await session.execute(text(
        "SELECT id, student_id, stop_id, status, bus_assignment_id FROM subscriptions "
        "WHERE line_id = :l AND status IN ('reserved','payment_review','active') ORDER BY created_at, id"
    ), {"l": line_id})).all()
    capacity: dict[uuid.UUID, int] = {}
    for a in buses:
        bus = await session.get(Bus, a.bus_id)
        capacity[a.id] = bus.capacity if bus else 0
    used = {a.id: 0 for a in buses}
    by_id = {a.id: a for a in buses}
    out: list[dict[str, Any]] = []
    pending = []
    for r in rows:
        manual = _uuid(r.bus_assignment_id)
        entry = {"subscription_id": _uuid(r.id), "student_id": _uuid(r.student_id), "stop_id": _uuid(r.stop_id),
                 "status": r.status, "assignment_id": None, "manual": False}
        if manual in by_id:
            entry["assignment_id"], entry["manual"] = manual, True
            used[manual] += 1
        else:
            pending.append(entry)
        out.append(entry)
    for entry in pending:
        if not buses:
            break
        stop = str(entry["stop_id"]) if entry["stop_id"] else None
        serving = [a for a in buses if a.stop_ids is None or (stop and stop in _ids(a.stop_ids))] or buses
        free = [a for a in serving if used[a.id] < capacity[a.id]]
        chosen = free[0] if free else min(serving, key=lambda a: used[a.id] - capacity[a.id])
        entry["assignment_id"] = chosen.id
        used[chosen.id] += 1
    return out


async def placement_of_student(session: AsyncSession, line_id: uuid.UUID, student_id: uuid.UUID) -> Optional[LineAssignment]:
    for p in await placements(session, line_id):
        if p["student_id"] == student_id and p["assignment_id"]:
            return await session.get(LineAssignment, p["assignment_id"])
    return None


async def _bus_snapshot(session: AsyncSession, line_id: uuid.UUID) -> dict[uuid.UUID, tuple]:
    """student -> (plate, driver id) for change notifications."""
    snap: dict[uuid.UUID, tuple] = {}
    cache: dict[uuid.UUID, tuple] = {}
    for p in await placements(session, line_id):
        aid = p["assignment_id"]
        if aid not in cache:
            a = await session.get(LineAssignment, aid) if aid else None
            bus = await session.get(Bus, a.bus_id) if a else None
            cache[aid] = (bus.plate_number if bus else None, a.driver_id if a else None)
        snap[p["student_id"]] = cache[aid]
    return snap


async def snapshot(session: AsyncSession, line_ids: list[uuid.UUID]) -> dict[uuid.UUID, dict]:
    return {lid: await _bus_snapshot(session, lid) for lid in {l for l in line_ids if l}}


async def after_change(session: AsyncSession, before: dict[uuid.UUID, dict]) -> int:
    """Tell every student whose bus or driver changed (once the university shows bus details),
    bring today's trips in line, and save. Returns how many students were told."""
    from app.modules.operations.service import add_notification, guardians_of

    visible, _ = await bus_details_visible(session)
    told = 0
    for line_id, old in before.items():
        new = await _bus_snapshot(session, line_id)
        line = await session.get(Line, line_id)
        for student_id, (plate, driver_id) in new.items():
            if old.get(student_id) == (plate, driver_id) or not visible or not plate:
                continue
            driver = await session.get(Driver, driver_id) if driver_id else None
            who = f"السائق {driver.name_ar or driver.full_name} ({driver.phone_number})" if driver else "السائق يُحدَّد قريبًا"
            body = f"حافلتك في خط {line.code if line else ''}: لوحة {plate}، {who}."
            add_notification(session, student_id, "bus_changed", "تغيّرت حافلتك", body, "card")
            for guardian_id in await guardians_of(session, student_id):
                add_notification(session, guardian_id, "bus_changed", "تغيّرت حافلة ابنك", body, "child_day", str(student_id))
            told += 1
    await session.flush()
    for line_id in before:
        await refresh_today(session, line_id)
    await session.commit()
    return told


# ---- Day trips follow the buses ----------------------------------------------------------------
async def desired_riders(session: AsyncSession, trip: Trip) -> dict[uuid.UUID, Optional[uuid.UUID]]:
    """student -> stop for the students this trip's bus carries."""
    from app.modules.operations.service import at_cairo

    buses = await line_assignments(session, trip.line_id)
    mine = next((a for a in buses if a.bus_id == trip.bus_id), None)
    dep_utc = at_cairo(trip.service_date, trip.departure_time)
    activated = {
        _uuid(r.student_id): r.activated_at
        for r in (await session.execute(text(
            "SELECT student_id, activated_at FROM subscriptions WHERE line_id = :l AND status = 'active'"
        ), {"l": trip.line_id})).all()
    }
    out: dict[uuid.UUID, Optional[uuid.UUID]] = {}
    for p in await placements(session, trip.line_id):
        if p["status"] != "active" or p["student_id"] not in activated:
            continue
        at = activated[p["student_id"]]
        if at and at >= dep_utc:
            continue
        if mine is None and len(buses) > 1:
            continue
        if mine is not None and p["assignment_id"] != mine.id:
            continue
        out[p["student_id"]] = p["stop_id"]
    return out


async def sync_roster(session: AsyncSession, trip: Trip) -> None:
    """Add the trip's missing riders and drop the ones who moved to another bus (only while they
    are still waiting, so no scan is ever lost)."""
    from app.modules.operations.models import Absence, AbsenceStatus

    want = await desired_riders(session, trip)
    stops = {s.id for s in (await session.scalars(select(Stop).where(Stop.line_id == trip.line_id))).all()}
    have = {r.student_id: r for r in (await session.scalars(select(TripRider).where(TripRider.trip_id == trip.id))).all()}
    for student_id, rider in have.items():
        if student_id not in want and rider.state in (RiderState.waiting, RiderState.not_going):
            await session.delete(rider)
    missing = [s for s in want if s not in have]
    if not missing:
        return
    away = {
        a.student_id: a
        for a in (await session.scalars(select(Absence).where(
            Absence.service_date == trip.service_date, Absence.status == AbsenceStatus.active,
            Absence.student_id.in_(missing),
        ))).all()
    }
    for student_id in missing:
        ab = away.get(student_id)
        stop_id = want[student_id]
        session.add(TripRider(
            trip_id=trip.id,
            student_id=student_id,
            stop_id=stop_id if stop_id in stops else None,
            state=RiderState.not_going if ab else RiderState.waiting,
            going_not_reason=ab.reason if ab else None,
        ))


async def refresh_today(session: AsyncSession, line_id: uuid.UUID) -> None:
    """Bring today's not-started trips of a line in step with its buses: a bus that left the line
    loses its untouched trip, the others get the current driver, supervisors and riders."""
    today = cairo_today()
    buses = {a.bus_id: a for a in await line_assignments(session, line_id)}
    trips = (await session.scalars(select(Trip).where(
        Trip.line_id == line_id, Trip.service_date == today, Trip.status == TripStatus.not_started,
    ))).all()
    for trip in trips:
        replaced = await session.scalar(select(TripReplacement.id).where(TripReplacement.trip_id == trip.id).limit(1))
        if replaced:
            continue
        a = buses.get(trip.bus_id)
        if a is None:
            touched = await session.scalar(select(TripRider.id).where(
                TripRider.trip_id == trip.id, TripRider.state.not_in([RiderState.waiting, RiderState.not_going]),
            ).limit(1))
            delayed = await session.scalar(select(TripDelay.id).where(TripDelay.trip_id == trip.id).limit(1))
            sos = await session.scalar(text("SELECT 1 FROM sos_reports WHERE trip_id = :t LIMIT 1"), {"t": str(trip.id)})
            if not (touched or delayed or sos):
                for rider in (await session.scalars(select(TripRider).where(TripRider.trip_id == trip.id))).all():
                    await session.delete(rider)
                await session.execute(text("UPDATE bus_live_positions SET trip_id = NULL WHERE trip_id = :t"), {"t": trip.id})
                await session.flush()
                await session.delete(trip)
            continue
        trip.driver_id = a.driver_id
        trip.supervisor_user_ids = _ids(a.supervisor_user_ids)
        trip.supervisor_user_id = _uuid(a.supervisor_user_ids[0]) if a.supervisor_user_ids else None
        await sync_roster(session, trip)
    await session.flush()


# ---- The office manages a line's buses ---------------------------------------------------------
async def _supervisor_accounts(session: AsyncSession, ids: list[uuid.UUID]) -> list[Account]:
    accounts = []
    for sid in dict.fromkeys(ids):
        acc = await session.get(Account, sid)
        if not acc or acc.role != "supervisor" or not acc.is_active:
            raise err(422, "NOT_A_SUPERVISOR", "Pick supervisor accounts only")
        accounts.append(acc)
    return accounts


async def _check_free(session: AsyncSession, a_id: Optional[uuid.UUID], bus_id: uuid.UUID,
                      supervisors: list[uuid.UUID]) -> None:
    other_bus = await session.scalar(select(LineAssignment).where(
        LineAssignment.bus_id == bus_id, LineAssignment.is_active.is_(True),
        *( [LineAssignment.id != a_id] if a_id else [] ),
    ).limit(1))
    if other_bus:
        line = await session.get(Line, other_bus.line_id)
        raise err(409, "BUS_ON_ANOTHER_LINE", "This bus already serves a line", line_code=line.code if line else None)
    for sid in supervisors:
        rows = (await session.scalars(select(LineAssignment).where(
            LineAssignment.is_active.is_(True), *( [LineAssignment.id != a_id] if a_id else [] ),
        ))).all()
        for row in rows:
            if str(sid) in _ids(row.supervisor_user_ids) or row.supervisor_user_id == sid:
                line = await session.get(Line, row.line_id)
                raise err(409, "SUPERVISOR_ON_ANOTHER_BUS", "A supervisor rides one bus a day",
                          line_code=line.code if line else None)


async def lines_of_driver(session: AsyncSession, driver_id: Optional[uuid.UUID]) -> list[uuid.UUID]:
    if not driver_id:
        return []
    return list((await session.scalars(select(LineAssignment.line_id).where(
        LineAssignment.driver_id == driver_id, LineAssignment.is_active.is_(True)))).all())


async def _release_driver(session: AsyncSession, driver_id: uuid.UUID, keep: Optional[uuid.UUID]) -> Optional[str]:
    """A driver drives one bus: taking him onto this bus takes him off the other (his account
    follows him to the new line and its students). Returns the line he left."""
    left = None
    for row in (await session.scalars(select(LineAssignment).where(
        LineAssignment.driver_id == driver_id, LineAssignment.is_active.is_(True),
    ))).all():
        if row.id == keep:
            continue
        row.driver_id = None
        line = await session.get(Line, row.line_id)
        left = line.code if line else None
    return left


def _check_stops(line: Line, stop_ids: Optional[list[uuid.UUID]]) -> Optional[list[str]]:
    if stop_ids is None:
        return None
    mine = {s.id for s in line.stops}
    if not stop_ids or any(s not in mine for s in stop_ids):
        raise err(422, "STOP_NOT_ON_LINE", "Pick stops of this line")
    return [str(s) for s in dict.fromkeys(stop_ids)]


async def add_bus_to_line(session: AsyncSession, user: Account, line_id: uuid.UUID, data: dict[str, Any]) -> dict[str, Any]:
    from app.common.audit import write_audit
    from app.modules.operations.service import _get_line

    line = await _get_line(session, line_id)
    bus = await session.get(Bus, data["bus_id"])
    if not bus or not bus.is_active:
        raise err(404, "BUS_NOT_FOUND")
    sups = [_uuid(s) for s in data.get("supervisor_ids") or []]
    await _supervisor_accounts(session, sups)
    await _check_free(session, None, bus.id, sups)
    driver_id = _uuid(data.get("driver_id")) or bus.default_driver_id
    before = await snapshot(session, [line.id, *await lines_of_driver(session, driver_id)])
    moved_from = None
    if driver_id:
        if not await session.get(Driver, driver_id):
            raise err(404, "DRIVER_NOT_FOUND")
        moved_from = await _release_driver(session, driver_id, None)
    a = LineAssignment(
        line_id=line.id, bus_id=bus.id, driver_id=driver_id,
        supervisor_user_ids=[str(s) for s in sups], supervisor_user_id=sups[0] if sups else None,
        stop_ids=_check_stops(line, [_uuid(s) for s in data["stop_ids"]] if data.get("stop_ids") is not None else None),
        starts_on=cairo_today(),
    )
    session.add(a)
    bus.is_spare = False
    await session.flush()
    await write_audit(session, actor_id=_uuid(user.id), action="line_bus_added", area="operations",
                      target=line.code, detail=bus.plate_number)
    told = await after_change(session, before)
    return {**await line_buses(session, line.id), "notified": told, "driver_moved_from": moved_from}


async def update_assignment(session: AsyncSession, user: Account, assignment_id: uuid.UUID, data: dict[str, Any]) -> dict[str, Any]:
    """Move the bus alone, the driver alone or both, change supervisors or the stops it serves."""
    from app.common.audit import write_audit
    from app.modules.operations.service import _get_line

    a = await session.get(LineAssignment, assignment_id)
    if not a or not a.is_active:
        raise err(404, "ASSIGNMENT_NOT_FOUND")
    old_line = a.line_id
    target_line = _uuid(data.get("line_id")) or a.line_id
    line = await _get_line(session, target_line)
    if not line.is_active:
        raise err(404, "LINE_NOT_FOUND")
    bus_id = _uuid(data.get("bus_id")) or a.bus_id
    bus = await session.get(Bus, bus_id)
    if not bus or not bus.is_active:
        raise err(404, "BUS_NOT_FOUND")
    sups = [_uuid(s) for s in data["supervisor_ids"]] if "supervisor_ids" in data else [_uuid(s) for s in _ids(a.supervisor_user_ids)]
    await _supervisor_accounts(session, sups)
    await _check_free(session, a.id, bus_id, sups)
    new_driver = _uuid(data.get("driver_id")) if "driver_id" in data else None
    before = await snapshot(session, [old_line, target_line, *await lines_of_driver(session, new_driver)])
    moved_from = None
    if "driver_id" in data:
        driver_id = _uuid(data["driver_id"])
        if driver_id:
            if not await session.get(Driver, driver_id):
                raise err(404, "DRIVER_NOT_FOUND")
            moved_from = await _release_driver(session, driver_id, a.id)
        a.driver_id = driver_id
    if target_line != old_line:
        # The bus moves to another line: its hand-placed students stay on the old line.
        await session.execute(text("UPDATE subscriptions SET bus_assignment_id = NULL WHERE bus_assignment_id = :a"), {"a": a.id})
        a.line_id = target_line
        a.stop_ids = None
    if "stop_ids" in data:
        a.stop_ids = _check_stops(line, [_uuid(s) for s in data["stop_ids"]] if data["stop_ids"] is not None else None)
    a.bus_id = bus_id
    a.supervisor_user_ids = [str(s) for s in sups]
    a.supervisor_user_id = sups[0] if sups else None
    bus.is_spare = False
    await session.flush()
    await write_audit(session, actor_id=_uuid(user.id), action="line_bus_changed", area="operations",
                      target=line.code, detail=bus.plate_number)
    told = await after_change(session, before)
    return {**await line_buses(session, target_line), "notified": told, "driver_moved_from": moved_from}


async def remove_assignment(session: AsyncSession, user: Account, assignment_id: uuid.UUID) -> dict[str, Any]:
    from app.common.audit import write_audit

    a = await session.get(LineAssignment, assignment_id)
    if not a or not a.is_active:
        raise err(404, "ASSIGNMENT_NOT_FOUND")
    before = await snapshot(session, [a.line_id])
    a.is_active = False
    a.ends_on = cairo_today()
    await session.execute(text("UPDATE subscriptions SET bus_assignment_id = NULL WHERE bus_assignment_id = :a"), {"a": a.id})
    await session.flush()
    line = await session.get(Line, a.line_id)
    await write_audit(session, actor_id=_uuid(user.id), action="line_bus_removed", area="operations",
                      target=line.code if line else "", detail=str(a.bus_id))
    told = await after_change(session, before)
    return {**await line_buses(session, a.line_id), "notified": told}


async def place_student(session: AsyncSession, user: Account, subscription_id: uuid.UUID,
                        assignment_id: Optional[uuid.UUID]) -> dict[str, Any]:
    from app.common.audit import write_audit

    row = (await session.execute(text(
        "SELECT id, line_id, status FROM subscriptions WHERE id = :s"), {"s": subscription_id})).first()
    if not row or row.status not in LIVE_STATUSES:
        raise err(404, "SUBSCRIPTION_NOT_FOUND")
    line_id = _uuid(row.line_id)
    if assignment_id:
        a = await session.get(LineAssignment, assignment_id)
        if not a or not a.is_active or a.line_id != line_id:
            raise err(422, "BUS_NOT_ON_LINE", "Pick a bus of the student's line")
    before = await snapshot(session, [line_id])
    await session.execute(text("UPDATE subscriptions SET bus_assignment_id = :a WHERE id = :s"),
                          {"a": assignment_id, "s": subscription_id})
    await write_audit(session, actor_id=_uuid(user.id), action="student_bus_set", area="operations",
                      target=str(subscription_id), detail=str(assignment_id))
    await after_change(session, before)
    return await line_buses(session, line_id)


def _expiry(d: Optional[date], term_end: Optional[date]) -> str:
    today = cairo_today()
    if d is None:
        return "missing"
    if d < today:
        return "expired"
    if term_end and d <= term_end:
        return "expires_in_term"
    return "ok"


async def line_buses(session: AsyncSession, line_id: uuid.UUID) -> dict[str, Any]:
    """The office's view of a line's buses: which stops each serves, who drives and supervises it,
    and which booked students it carries. Students never see this split."""
    from app.modules.operations.service import _get_line, hhmm, student_display

    line = await _get_line(session, line_id)
    try:
        term_end = (await current_term(session)).ends_on
    except HTTPException:
        term_end = None
    buses = await line_assignments(session, line.id)
    placed = await placements(session, line.id)
    stops = {s.id: s for s in line.stops}
    counts: dict[Optional[uuid.UUID], int] = {}
    for p in placed:
        counts[p["assignment_id"]] = counts.get(p["assignment_id"], 0) + 1
    out_buses = []
    for index, a in enumerate(buses, start=1):
        bus = await session.get(Bus, a.bus_id)
        drv = await session.get(Driver, a.driver_id) if a.driver_id else None
        sups = []
        for sid in _ids(a.supervisor_user_ids):
            acc = await session.get(Account, _uuid(sid))
            if acc:
                sups.append({"user_id": str(acc.id), "identifier": acc.identifier,
                             "name": person_name(acc.name, acc.name_ar), "phone": acc.phone})
        riders = counts.get(a.id, 0)
        out_buses.append({
            "assignment_id": str(a.id),
            "number": index,
            "bus": {"bus_id": str(bus.id), "plate": bus.plate_number, "bus_type": bus.bus_type.value,
                    "seats": bus.capacity, "inspection": _expiry(bus.inspection_expires_on, term_end)} if bus else None,
            "driver": {"driver_id": str(drv.id), "name": drv.name_ar or drv.full_name, "phone": drv.phone_number,
                       "license": _expiry(drv.license_expires_on, term_end)} if drv else None,
            "supervisors": sups,
            "stop_ids": _ids(a.stop_ids) if a.stop_ids is not None else None,
            "riders": riders,
            "over_capacity": bool(bus and riders > bus.capacity),
        })
    students = []
    for p in placed:
        name, identifier = await student_display(session, p["student_id"])
        stop = stops.get(p["stop_id"]) if p["stop_id"] else None
        students.append({
            "subscription_id": str(p["subscription_id"]), "student_id": str(p["student_id"]),
            "name": name, "identifier": identifier, "status": p["status"],
            "stop_id": str(stop.id) if stop else None, "stop_name": stop.ar_name if stop else "",
            "stop_order": stop.stop_order if stop else None, "pickup_time": hhmm(stop.pickup_time) if stop else None,
            "assignment_id": str(p["assignment_id"]) if p["assignment_id"] else None, "manual": p["manual"],
        })
    students.sort(key=lambda s: (s["stop_order"] or 10_000, s["name"]))
    bus_seats = sum(b["bus"]["seats"] for b in out_buses if b["bus"])
    return {
        "line": {"line_id": str(line.id), "code": line.code, "name": line.ar_name},
        "seats": line.total_seats,
        "booked": len(placed),
        "bus_seats": bus_seats,
        "leftover_seats": bus_seats - len(placed),
        "stops": [{"stop_id": str(s.id), "order": s.stop_order, "name": s.ar_name, "pickup_time": hhmm(s.pickup_time),
                   "booked": sum(1 for p in placed if p["stop_id"] == s.id)} for s in line.stops],
        "buses": out_buses,
        "students": students,
        "unplaced": counts.get(None, 0),
    }


# ---- Planning: how many buses of which type ------------------------------------------------------
def suggest_mix(riders: int) -> list[dict[str, Any]]:
    """The mix with the fewest empty seats that still seats everyone, then the fewest buses."""
    if riders <= 0:
        return []
    sizes = [seats_of(t) for t in PLAN_TYPES]
    best = None
    limits = [riders // s + 2 for s in sizes]
    for counts in product(*(range(n + 1) for n in limits)):
        total = sum(c * s for c, s in zip(counts, sizes))
        if total < riders:
            continue
        key = (total - riders, sum(counts))
        if best is None or key < best[0]:
            best = (key, counts)
    return [{"bus_type": t, "count": c} for t, c in zip(PLAN_TYPES, best[1]) if c]


def mix_seats(items: Optional[list]) -> int:
    return sum(seats_of(i["bus_type"]) * int(i["count"]) for i in (items or []))


async def planning(session: AsyncSession) -> dict[str, Any]:
    from app.modules.operations.service import line_code_key

    lines = sorted((await session.scalars(
        select(Line).options(selectinload(Line.stops)).where(Line.is_active.is_(True))
    )).all(), key=lambda l: line_code_key(l.code))
    rows = (await session.execute(text(
        "SELECT line_id, stop_id, count(*) AS n FROM subscriptions "
        "WHERE status IN ('reserved','payment_review','active') GROUP BY line_id, stop_id"
    ))).all()
    per_stop: dict[uuid.UUID, dict[uuid.UUID, int]] = {}
    for r in rows:
        per_stop.setdefault(_uuid(r.line_id), {})[_uuid(r.stop_id)] = int(r.n)
    totals: dict[str, int] = {t: 0 for t in PLAN_TYPES}
    out = []
    for line in lines:
        stops = per_stop.get(line.id, {})
        booked = sum(stops.values())
        suggested = suggest_mix(booked)
        chosen = line.bus_plan if line.bus_plan is not None else suggested
        for item in chosen:
            totals[item["bus_type"]] = totals.get(item["bus_type"], 0) + int(item["count"])
        now = await line_assignments(session, line.id)
        out.append({
            "line": {"line_id": str(line.id), "code": line.code, "name": line.ar_name},
            "seats": line.total_seats,
            "booked": booked,
            "seats_left": max(line.total_seats - booked, 0),
            "by_stop": [{"stop_id": str(s.id), "order": s.stop_order, "name": s.ar_name, "booked": stops.get(s.id, 0)}
                        for s in line.stops],
            "suggested": suggested,
            "suggested_seats": mix_seats(suggested),
            "plan": line.bus_plan,
            "plan_seats": mix_seats(chosen),
            "leftover_seats": mix_seats(chosen) - booked,
            "buses_now": len(now),
        })
    return {
        "lines": out,
        "totals": {
            "booked": sum(l["booked"] for l in out),
            "seats": sum(l["seats"] for l in out),
            "by_type": [{"bus_type": t, "count": n} for t, n in totals.items() if n],
            "bus_seats": mix_seats([{"bus_type": t, "count": n} for t, n in totals.items()]),
        },
    }


async def set_bus_plan(session: AsyncSession, user: Account, line_id: uuid.UUID, items: Optional[list[dict]]) -> dict[str, Any]:
    from app.common.audit import write_audit
    from app.modules.operations.service import _get_line

    line = await _get_line(session, line_id)
    clean = None
    if items is not None:
        merged: dict[str, int] = {}
        for i in items:
            if i["count"]:
                merged[i["bus_type"]] = merged.get(i["bus_type"], 0) + int(i["count"])
        clean = [{"bus_type": t, "count": merged[t]} for t in PLAN_TYPES if merged.get(t)]
    line.bus_plan = clean
    await write_audit(session, actor_id=_uuid(user.id), action="bus_plan_changed", area="operations",
                      target=line.code, detail=str(clean))
    await session.commit()
    plan = await planning(session)
    return next(l for l in plan["lines"] if l["line"]["line_id"] == str(line.id))


# ---- Supervisors -------------------------------------------------------------------------------
async def supervisors(session: AsyncSession) -> dict[str, Any]:
    accounts = (await session.scalars(select(Account).where(
        Account.role == "supervisor", Account.is_active.is_(True)).order_by(Account.identifier))).all()
    rows = (await session.scalars(select(LineAssignment).where(LineAssignment.is_active.is_(True)))).all()
    on: dict[str, LineAssignment] = {}
    for a in rows:
        for sid in _ids(a.supervisor_user_ids) or ([str(a.supervisor_user_id)] if a.supervisor_user_id else []):
            on[sid] = a
    items = []
    for acc in accounts:
        a = on.get(str(acc.id))
        line = await session.get(Line, a.line_id) if a else None
        bus = await session.get(Bus, a.bus_id) if a else None
        items.append({"user_id": str(acc.id), "identifier": acc.identifier, "name": person_name(acc.name, acc.name_ar),
                      "phone": acc.phone,
                      "on_bus": {"assignment_id": str(a.id), "line_code": line.code if line else "",
                                 "plate": bus.plate_number if bus else ""} if a else None})
    return {"items": items}


async def next_identifier(session: AsyncSession, prefix: str) -> str:
    used = (await session.scalars(select(Account.identifier).where(Account.identifier.like(prefix + "-%")))).all()
    nums = [int(v.rsplit("-", 1)[1]) for v in used if v.rsplit("-", 1)[-1].isdigit()]
    return f"{prefix}-{max([1000, *nums]) + 1}"


async def create_supervisor(session: AsyncSession, user: Account, data: dict[str, Any]) -> dict[str, Any]:
    from app.common.audit import write_audit
    from app.modules.auth.service import normalize_identifier

    if await session.scalar(select(Account.id).where(Account.phone == data["phone"])):
        raise err(409, "PHONE_TAKEN", "Phone number is already in use")
    identifier = await next_identifier(session, "SUP")
    acc = Account(identifier=identifier, identifier_key=normalize_identifier(identifier), phone=data["phone"],
                  name=(data.get("name_en") or data["name_ar"]).strip(), name_ar=data["name_ar"].strip(),
                  role="supervisor", is_active=True)
    session.add(acc)
    await session.flush()
    await write_audit(session, actor_id=_uuid(user.id), action="supervisor_created", area="operations", target=identifier)
    await session.commit()
    return await supervisors(session)


# ---- Abu El Hol: the term's bus request -----------------------------------------------------------
def _clean_items(items: list[dict]) -> list[dict]:
    merged: dict[str, int] = {}
    for i in items:
        merged[i["bus_type"]] = merged.get(i["bus_type"], 0) + int(i["count"])
    out = [{"bus_type": t, "count": merged[t]} for t in PLAN_TYPES if merged.get(t)]
    if not out:
        raise err(422, "NO_BUSES_ASKED", "Ask for at least one bus")
    return out


async def _reference(session: AsyncSession) -> str:
    year = cairo_today().year
    n = await session.scalar(text("SELECT count(*) FROM fleet_requests WHERE reference LIKE :p"), {"p": f"FLT-{year}-%"})
    return f"FLT-{year}-{int(n or 0) + 1:04d}"


def _step(user: Account, side: str, action: str, items: Optional[list], note: Optional[str]) -> dict[str, Any]:
    return {"by": side, "action": action, "items": items, "note": note,
            "by_name": person_name(user.name, user.name_ar), "at": utcnow().isoformat()}


async def _notify_role(session: AsyncSession, role: str, title: str, body: str, link_id: str) -> None:
    from app.modules.operations.service import add_notification

    for acc_id in (await session.scalars(select(Account.id).where(Account.role == role, Account.is_active.is_(True)))).all():
        add_notification(session, acc_id, "fleet_request", title, body, "fleet_request", link_id)


async def create_fleet_request(session: AsyncSession, user: Account, data: dict[str, Any]) -> dict[str, Any]:
    items = _clean_items(data["items"])
    try:
        term_id = (await current_term(session)).id
    except HTTPException:
        term_id = None
    req = FleetRequest(reference=await _reference(session), term_id=term_id, items=items,
                       needed_by=data.get("needed_by"), note=data.get("note"),
                       status=FleetRequestStatus.waiting_company, created_by=_uuid(user.id),
                       history=[_step(user, "office", "sent", items, data.get("note"))])
    session.add(req)
    await session.flush()
    await _notify_role(session, "bus_company", "طلب باصات جديد من الجامعة",
                       f"طلب {req.reference}: {_items_text(items)}.", str(req.id))
    await session.commit()
    return await fleet_request_detail(session, user, req.id)


TYPE_AR = {"large_bus": "باص كبير", "midibus": "ميدي باص", "coaster": "كوستر", "minibus": "هايس"}


def _items_text(items: list[dict]) -> str:
    return "، ".join(f"{i['count']} {TYPE_AR.get(i['bus_type'], i['bus_type'])}" for i in items)


async def reply_fleet_request(session: AsyncSession, user: Account, request_id: uuid.UUID, data: dict[str, Any]) -> dict[str, Any]:
    """Either side accepts the numbers on the table, or answers with its own (the office may also
    change its request while Abu El Hol has not answered yet). Only the office cancels."""
    req = await session.get(FleetRequest, request_id, with_for_update=True)
    if not req:
        raise err(404, "FLEET_REQUEST_NOT_FOUND")
    side = "company" if user.role == "bus_company" else "office"
    action = data["action"]
    if req.status in (FleetRequestStatus.agreed, FleetRequestStatus.cancelled):
        raise err(409, "FLEET_REQUEST_CLOSED")
    waiting_on = "company" if req.status == FleetRequestStatus.waiting_company else "office"
    if action == "cancel":
        if side != "office":
            raise err(403, "FORBIDDEN")
        req.status = FleetRequestStatus.cancelled
    elif action == "accept":
        if side != waiting_on:
            raise err(409, "NOT_YOUR_TURN", "The other side has to answer")
        req.status = FleetRequestStatus.agreed
    else:  # counter: new numbers on the table
        if side == "company" and waiting_on != "company":
            raise err(409, "NOT_YOUR_TURN", "The office has to answer")
        req.items = _clean_items(data.get("items") or [])
        req.status = FleetRequestStatus.waiting_office if side == "company" else FleetRequestStatus.waiting_company
    req.history = [*(req.history or []), _step(user, side, action, req.items if action == "counter" else None, data.get("note"))]
    title = {"accept": "تم الاتفاق على طلب الباصات", "counter": "رد جديد على طلب الباصات",
             "cancel": "أُلغي طلب الباصات"}[action]
    body = f"طلب {req.reference}: {_items_text(req.items)}." + (f" {data['note']}" if data.get("note") else "")
    await _notify_role(session, "transport_admin" if side == "company" else "bus_company", title, body, str(req.id))
    await session.commit()
    return await fleet_request_detail(session, user, req.id)


def _file(key: Optional[str]) -> Optional[str]:
    return f"/api/v1/files/{key}" if key else None


def _unit_out(u: FleetUnit, term_end: Optional[date], show_ids: bool) -> dict[str, Any]:
    return {
        "unit_id": str(u.id), "bus_type": u.bus_type.value, "plate": u.plate_number,
        "inspection_expires_on": u.inspection_expires_on, "inspection": _expiry(u.inspection_expires_on, term_end),
        "bus_license_photo_url": _file(u.bus_license_photo_key), "bus_photo_url": _file(u.bus_photo_key),
        "driver": {
            "name_ar": u.driver_name_ar, "name_en": u.driver_name_en, "phone": u.driver_phone,
            "national_id": u.driver_national_id if show_ids else None,
            "license_number": u.driver_license_number, "license_expires_on": u.driver_license_expires_on,
            "license": _expiry(u.driver_license_expires_on, term_end),
            "photo_url": _file(u.driver_photo_key) if show_ids else None,
            "license_photo_url": _file(u.driver_license_photo_key) if show_ids else None,
        },
        "status": u.status.value, "rejection_reason": u.rejection_reason,
        "replaces_unit_id": str(u.replaces_unit_id) if u.replaces_unit_id else None,
        "bus_id": str(u.bus_id) if u.bus_id else None, "submitted_at": u.created_at, "reviewed_at": u.reviewed_at,
    }


async def _term_end(session: AsyncSession) -> Optional[date]:
    try:
        return (await current_term(session)).ends_on
    except HTTPException:
        return None


async def fleet_request_detail(session: AsyncSession, user: Account, request_id: uuid.UUID) -> dict[str, Any]:
    req = await session.get(FleetRequest, request_id)
    if not req:
        raise err(404, "FLEET_REQUEST_NOT_FOUND")
    term_end = await _term_end(session)
    units = (await session.scalars(select(FleetUnit).where(FleetUnit.request_id == req.id).order_by(FleetUnit.created_at))).all()
    counted = {}
    for u in units:
        if u.status != FleetUnitStatus.rejected:
            counted[u.bus_type.value] = counted.get(u.bus_type.value, 0) + 1
    side = "company" if user.role == "bus_company" else "office"
    waiting_on = {"waiting_company": "company", "waiting_office": "office"}.get(req.status.value)
    return {
        "request_id": str(req.id), "reference": req.reference, "status": req.status.value,
        "items": req.items, "needed_by": req.needed_by, "note": req.note,
        "history": req.history or [], "created_at": req.created_at,
        "your_turn": waiting_on == side and user.role != "super_admin",
        "units": [_unit_out(u, term_end, show_ids=user.role in ("transport_admin", "super_admin", "bus_company")) for u in units],
        "units_needed": [{"bus_type": i["bus_type"], "count": i["count"], "offered": counted.get(i["bus_type"], 0)}
                         for i in (req.items or [])] if req.status == FleetRequestStatus.agreed else [],
    }


async def fleet_requests(session: AsyncSession, user: Account) -> dict[str, Any]:
    rows = (await session.scalars(select(FleetRequest).order_by(FleetRequest.created_at.desc()))).all()
    side = "company" if user.role == "bus_company" else "office"
    items = []
    for req in rows:
        waiting_on = {"waiting_company": "company", "waiting_office": "office"}.get(req.status.value)
        pending_units = await session.scalar(text(
            "SELECT count(*) FROM fleet_units WHERE request_id = :r AND status = 'submitted'"), {"r": req.id})
        items.append({"request_id": str(req.id), "reference": req.reference, "status": req.status.value,
                      "items": req.items, "needed_by": req.needed_by, "created_at": req.created_at,
                      "your_turn": waiting_on == side and user.role != "super_admin",
                      "units_waiting_review": int(pending_units or 0)})
    return {"items": items}


async def submit_unit(session: AsyncSession, user: Account, request_id: uuid.UUID, data: dict[str, Any]) -> dict[str, Any]:
    """Abu El Hol offers one bus and its driver with their papers; no line (the office places it)."""
    from app.modules.subscriptions.router import decode_file, store_file

    req = await session.get(FleetRequest, request_id, with_for_update=True)
    if not req:
        raise err(404, "FLEET_REQUEST_NOT_FOUND")
    if req.status != FleetRequestStatus.agreed:
        raise err(409, "FLEET_REQUEST_NOT_AGREED", "Agree on the numbers first")
    bus_type = data["bus_type"]
    agreed = next((int(i["count"]) for i in req.items if i["bus_type"] == bus_type), 0)
    offered = await session.scalar(text(
        "SELECT count(*) FROM fleet_units WHERE request_id = :r AND bus_type = :t AND status <> 'rejected'"
    ), {"r": req.id, "t": bus_type})
    if int(offered or 0) >= agreed:
        raise err(409, "ENOUGH_BUSES_OF_TYPE", "All the agreed buses of this type were sent")
    plate = data["plate"].strip()
    if await session.scalar(select(Bus.id).where(Bus.plate_number == plate)) or await session.scalar(text(
            "SELECT 1 FROM fleet_units WHERE plate_number = :p AND status <> 'rejected'"), {"p": plate}):
        raise err(409, "PLATE_TAKEN", "This plate is already registered")
    images = {"image/jpeg", "image/png", "image/webp", "application/pdf"}

    def save(name: str) -> Optional[str]:
        f = data.get(name)
        if not f:
            return None
        from app.modules.subscriptions.router import ReceiptFileIn

        file = f if isinstance(f, ReceiptFileIn) else ReceiptFileIn(**f)
        return store_file(session, decode_file(file, images), file.content_type)

    unit = FleetUnit(
        request_id=req.id, bus_type=BusType(bus_type), plate_number=plate,
        bus_license_photo_key=save("bus_license_photo"), bus_photo_key=save("bus_photo"),
        inspection_expires_on=data.get("inspection_expires_on"),
        driver_name_ar=data["driver_name_ar"].strip(), driver_name_en=(data.get("driver_name_en") or "").strip() or None,
        driver_phone=data["driver_phone"], driver_national_id=data["driver_national_id"],
        driver_license_number=data.get("driver_license_number"),
        driver_license_expires_on=data.get("driver_license_expires_on"),
        driver_photo_key=save("driver_photo"), driver_license_photo_key=save("driver_license_photo"),
        replaces_unit_id=_uuid(data.get("replaces_unit_id")),
    )
    session.add(unit)
    await session.flush()
    await _notify_role(session, "transport_admin", "باص وسائق جديدان للمراجعة",
                       f"طلب {req.reference}: لوحة {plate}، السائق {unit.driver_name_ar}.", str(req.id))
    await session.commit()
    return await fleet_request_detail(session, user, req.id)


async def review_unit(session: AsyncSession, user: Account, unit_id: uuid.UUID, data: dict[str, Any]) -> dict[str, Any]:
    """The office approves a bus with its driver (they join the fleet and the driver gets an
    account) or rejects it with a reason, and Abu El Hol sends a replacement on the same request."""
    from app.common.audit import write_audit
    from app.modules.auth.service import normalize_identifier

    unit = await session.get(FleetUnit, unit_id, with_for_update=True)
    if not unit:
        raise err(404, "FLEET_UNIT_NOT_FOUND")
    if unit.status != FleetUnitStatus.submitted:
        raise err(409, "ALREADY_REVIEWED")
    req = await session.get(FleetRequest, unit.request_id)
    if data["decision"] == "reject":
        if not (data.get("reason") or "").strip():
            raise err(422, "REASON_REQUIRED")
        unit.status = FleetUnitStatus.rejected
        unit.rejection_reason = data["reason"].strip()[:300]
        await _notify_role(session, "bus_company", "رُفض باص أو سائق",
                           f"طلب {req.reference}: لوحة {unit.plate_number}. السبب: {unit.rejection_reason}. أرسل بديلًا.",
                           str(req.id))
    else:
        if await session.scalar(select(Bus.id).where(Bus.plate_number == unit.plate_number)):
            raise err(409, "PLATE_TAKEN")
        account = await session.scalar(select(Account).where(Account.phone == unit.driver_phone, Account.role == "driver"))
        if account is None:
            if await session.scalar(select(Account.id).where(Account.phone == unit.driver_phone)):
                raise err(409, "PHONE_TAKEN", "This phone belongs to another account")
            identifier = await next_identifier(session, "DRV")
            account = Account(identifier=identifier, identifier_key=normalize_identifier(identifier),
                              phone=unit.driver_phone, name=unit.driver_name_en or unit.driver_name_ar,
                              name_ar=unit.driver_name_ar, role="driver", is_active=True)
            session.add(account)
            await session.flush()
        driver = await session.scalar(select(Driver).where(Driver.user_id == account.id))
        if driver is None:
            driver = Driver(user_id=account.id, full_name=unit.driver_name_ar, phone_number=unit.driver_phone)
            session.add(driver)
        driver.name_ar, driver.name_en = unit.driver_name_ar, unit.driver_name_en
        driver.national_id = unit.driver_national_id
        if unit.driver_license_number and not await session.scalar(select(Driver.id).where(
                Driver.license_number == unit.driver_license_number, Driver.user_id != account.id)):
            driver.license_number = unit.driver_license_number
        driver.license_expires_on = unit.driver_license_expires_on
        driver.photo_key, driver.license_photo_key = unit.driver_photo_key, unit.driver_license_photo_key
        driver.is_active = True
        await session.flush()
        bus = Bus(plate_number=unit.plate_number, bus_code=f"ABH-{unit.plate_number}"[:50], bus_type=unit.bus_type,
                  capacity=seats_of(unit.bus_type.value), owner=BusOwner.abu_el_hol, default_driver_id=driver.id,
                  is_spare=True, license_photo_key=unit.bus_license_photo_key, photo_key=unit.bus_photo_key,
                  inspection_expires_on=unit.inspection_expires_on)
        session.add(bus)
        await session.flush()
        unit.status = FleetUnitStatus.approved
        unit.bus_id, unit.driver_id = bus.id, driver.id
        await _notify_role(session, "bus_company", "اعتُمد باص وسائق",
                           f"طلب {req.reference}: لوحة {unit.plate_number}، السائق {unit.driver_name_ar} (حسابه {account.identifier}).",
                           str(req.id))
    unit.reviewed_by, unit.reviewed_at = _uuid(user.id), utcnow()
    await write_audit(session, actor_id=_uuid(user.id), action=f"fleet_unit_{unit.status.value}", area="operations",
                      target=unit.plate_number, detail=unit.rejection_reason or "")
    await session.commit()
    return await fleet_request_detail(session, user, req.id)
