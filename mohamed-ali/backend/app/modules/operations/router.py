"""FastAPI routes for operations (lines, trips, attendance, absences, admin, bus company)."""

import uuid
from app.common.i18n import person_name
from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, Header, Query
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db_session
from app.common.audit import write_audit
from app.security.guardian import require_linked_child
from app.modules.auth.dependencies import (
    get_current_account,
    require_roles,
    require_same_origin,
)
from app.modules.auth.models import Account
from app.modules.operations import service
from app.modules.operations.models import Bus, Driver, LineAssignment, Trip, TripReplacement, cairo_today, utcnow
from app.modules.operations.schemas import (
    AbsenceIn,
    AssignmentIn,
    BusCompanyReplyIn,
    BusIn,
    BusUpdate,
    BusCompanyDriverIn,
    BusCompanyDriverAssignment,
    DelayIn,
    DriverIn,
    DriverUpdate,
    LineCreate,
    LineDetailOut,
    LineMergeIn,
    LineOut,
    LineUpdate,
    ReplacementIn,
    ReturnTimeIn,
    ScanIn,
)

router = APIRouter(tags=["operations"])

rider_only = require_roles("student", "employee")
parent_only = require_roles("parent")
crew_only = require_roles("driver", "supervisor")
office = require_roles("transport_admin", "super_admin")
transport_only = require_roles("transport_admin")  # super_admin gets 403
lines_read = require_roles("transport_admin", "super_admin", "student_affairs")  # students page filter
bus_company_view = require_roles("bus_company", "super_admin")
bus_company_only = require_roles("bus_company")  # super_admin gets 403
csrf = Depends(require_same_origin)


def get_lang(accept_language: str = Header(default="ar")) -> str:
    return "en" if accept_language.strip().lower().startswith("en") else "ar"


def idempotency_key(
    idempotency_key_header: Optional[str] = Header(default=None, alias="Idempotency-Key"),
) -> Optional[str]:
    return idempotency_key_header


# ---- Lines (all authenticated users) ----
@router.get("/lines", response_model=list[LineOut])
async def get_lines(
    session: AsyncSession = Depends(get_db_session),
    lang: str = Depends(get_lang),
    user: Account = Depends(get_current_account),
):
    return await service.list_lines(session, lang)


@router.get("/lines/{line_id}", response_model=LineDetailOut)
async def get_line(
    line_id: uuid.UUID,
    session: AsyncSession = Depends(get_db_session),
    lang: str = Depends(get_lang),
    user: Account = Depends(get_current_account),
):
    return await service.line_detail(session, user, line_id, lang)


# ---- Student: absences, attendance, next trip ----
@router.get("/absences/me")
async def get_my_absences(
    session: AsyncSession = Depends(get_db_session),
    user: Account = Depends(rider_only),
):
    return await service.my_absences(session, service.as_uuid(user.id))


@router.post("/absences", status_code=201, dependencies=[csrf])
async def post_absence(
    body: AbsenceIn,
    session: AsyncSession = Depends(get_db_session),
    user: Account = Depends(rider_only),
    key: Optional[str] = Depends(idempotency_key),
):
    uid = service.as_uuid(user.id)
    return await service.run_idempotent(
        session, uid, key, "POST /absences", lambda: service.create_absence(session, uid, body)
    )


@router.post("/absences/{absence_id}/cancel", dependencies=[csrf])
async def post_cancel_absence(
    absence_id: uuid.UUID,
    session: AsyncSession = Depends(get_db_session),
    user: Account = Depends(rider_only),
    key: Optional[str] = Depends(idempotency_key),
):
    uid = service.as_uuid(user.id)
    return await service.run_idempotent(
        session,
        uid,
        key,
        f"POST /absences/{absence_id}/cancel",
        lambda: service.cancel_absence(session, uid, absence_id),
    )


@router.get("/attendance/me")
async def get_my_attendance(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    outcome: Optional[str] = None,
    session: AsyncSession = Depends(get_db_session),
    lang: str = Depends(get_lang),
    user: Account = Depends(rider_only),
):
    return await service.my_attendance(session, service.as_uuid(user.id), lang, page, page_size, outcome)


@router.get("/trips/next")
async def get_next_trip(
    session: AsyncSession = Depends(get_db_session),
    lang: str = Depends(get_lang),
    user: Account = Depends(rider_only),
):
    return await service.next_trip_for_student(session, service.as_uuid(user.id), lang)


# ---- Parent: child day ----
@router.get("/parent/children/{student_id}/day")
async def get_parent_child_day(
    student_id: uuid.UUID,
    session: AsyncSession = Depends(get_db_session),
    lang: str = Depends(get_lang),
    user: Account = Depends(parent_only),
):
    await require_linked_child(session, user.id, student_id)
    return await service.parent_child_day(session, user, student_id, lang)


# ---- Crew (driver / supervisor) ----
@router.get("/driver/trip/today")
async def get_driver_today(
    session: AsyncSession = Depends(get_db_session),
    lang: str = Depends(get_lang),
    user: Account = Depends(crew_only),
):
    return await service.crew_today(session, user, lang)


@router.post("/trips/{trip_id}/start", dependencies=[csrf])
async def post_start_trip(
    trip_id: uuid.UUID,
    session: AsyncSession = Depends(get_db_session),
    user: Account = Depends(crew_only),
    key: Optional[str] = Depends(idempotency_key),
):
    uid = service.as_uuid(user.id)
    return await service.run_idempotent(
        session, uid, key, f"POST /trips/{trip_id}/start", lambda: service.start_trip(session, user, trip_id)
    )


@router.post("/trips/{trip_id}/end", dependencies=[csrf])
async def post_end_trip(
    trip_id: uuid.UUID,
    session: AsyncSession = Depends(get_db_session),
    user: Account = Depends(crew_only),
    key: Optional[str] = Depends(idempotency_key),
):
    uid = service.as_uuid(user.id)
    return await service.run_idempotent(
        session, uid, key, f"POST /trips/{trip_id}/end", lambda: service.end_trip(session, user, trip_id)
    )


@router.post("/trips/{trip_id}/scan", operation_id="post_trip_scan", dependencies=[csrf])
async def post_scan(
    trip_id: uuid.UUID,
    body: ScanIn,
    session: AsyncSession = Depends(get_db_session),
    user: Account = Depends(crew_only),
    key: Optional[str] = Depends(idempotency_key),
):
    uid = service.as_uuid(user.id)
    return await service.run_idempotent(
        session, uid, key, f"POST /trips/{trip_id}/scan", lambda: service.scan(session, user, trip_id, body)
    )


@router.post("/trips/{trip_id}/delay", status_code=201, dependencies=[csrf])
async def post_delay(
    trip_id: uuid.UUID,
    body: DelayIn,
    session: AsyncSession = Depends(get_db_session),
    user: Account = Depends(crew_only),
    key: Optional[str] = Depends(idempotency_key),
):
    uid = service.as_uuid(user.id)
    return await service.run_idempotent(
        session, uid, key, f"POST /trips/{trip_id}/delay", lambda: service.report_delay(session, user, trip_id, body)
    )


# ---- Transport office: monitoring ----
@router.get("/admin/live")
async def get_admin_live(
    session: AsyncSession = Depends(get_db_session),
    user: Account = Depends(office),
):
    return await service.live_overview(session)


@router.get("/admin/lines")
async def get_admin_lines(
    session: AsyncSession = Depends(get_db_session),
    user: Account = Depends(lines_read),
):
    return await service.admin_lines(session)


@router.get("/admin/lines/{line_id}")
async def get_admin_line(
    line_id: uuid.UUID,
    session: AsyncSession = Depends(get_db_session),
    user: Account = Depends(office),
):
    return await service.admin_line_detail(session, line_id)


@router.get("/admin/attendance")
async def get_admin_attendance(
    line_id: uuid.UUID,
    date: Optional[date] = None,
    session: AsyncSession = Depends(get_db_session),
    lang: str = Depends(get_lang),
    user: Account = Depends(office),
):
    return await service.admin_attendance(session, line_id, date, lang)


@router.get("/admin/trips/{trip_id}/riders")
async def get_admin_trip_riders(
    trip_id: uuid.UUID,
    session: AsyncSession = Depends(get_db_session),
    user: Account = Depends(office),
):
    trip = await service._trip_or_404(session, trip_id)
    return {"counts": await service._counts(session, trip.id), "riders": await service.riders_of_trip(session, trip)}


# ---- Transport office: CRUD ----
@router.post("/admin/lines", dependencies=[csrf])
async def post_admin_line(
    body: LineCreate,
    session: AsyncSession = Depends(get_db_session),
    user: Account = Depends(office),
    key: str = Header(alias="Idempotency-Key", min_length=1),
):
    return await service.run_idempotent(
        session,
        service.as_uuid(user.id),
        key,
        "POST /admin/lines",
        lambda: service.create_line(session, user, body),
    )


@router.patch("/admin/lines/{line_id}", dependencies=[csrf])
async def patch_admin_line(
    line_id: uuid.UUID,
    body: LineUpdate,
    session: AsyncSession = Depends(get_db_session),
    user: Account = Depends(office),
):
    return await service.update_line(session, user, line_id, body)


@router.delete("/admin/lines/{line_id}", dependencies=[csrf])
async def delete_admin_line(
    line_id: uuid.UUID,
    session: AsyncSession = Depends(get_db_session),
    user: Account = Depends(office),
    key: str = Header(alias="Idempotency-Key", min_length=1),
):
    return await service.delete_line(session, user, line_id)


@router.post("/admin/lines/merge/preview", dependencies=[csrf])
async def preview_admin_line_merge(
    body: LineMergeIn,
    session: AsyncSession = Depends(get_db_session),
    user: Account = Depends(office),
):
    return await service.preview_line_merge(session, body)


@router.post("/admin/lines/merge", dependencies=[csrf])
async def merge_admin_lines(
    body: LineMergeIn,
    session: AsyncSession = Depends(get_db_session),
    user: Account = Depends(office),
    key: str = Header(alias="Idempotency-Key", min_length=1),
):
    return await service.merge_lines(session, user, body)


@router.get("/admin/buses")
async def get_admin_buses(
    session: AsyncSession = Depends(get_db_session),
    user: Account = Depends(office),
):
    return await service.admin_buses(session)


@router.post("/admin/buses", status_code=201, dependencies=[csrf])
async def post_admin_bus(
    body: BusIn,
    session: AsyncSession = Depends(get_db_session),
    user: Account = Depends(office),
):
    exists = await session.scalar(
        select(Bus.id).where(or_(Bus.plate_number == body.plate_number, Bus.bus_code == body.bus_code))
    )
    if exists:
        raise service.err(409, "CONFLICT", "plate or bus code already exists")
    b = Bus(
        plate_number=body.plate_number,
        bus_code=body.bus_code,
        gps_device_id=body.gps_device_id,
        bus_type=body.bus_type,
        capacity=body.capacity or service.SEATS_BY_BUS_TYPE[body.bus_type.value],
        owner=body.owner,
        default_driver_id=body.default_driver_id,
        is_spare=body.is_spare,
    )
    session.add(b)
    service.record_audit(service.as_uuid(user.id), "bus_created", "operations", body.plate_number)
    await session.commit()
    return {"id": str(b.id)}


@router.patch("/admin/buses/{bus_id}", dependencies=[csrf])
async def patch_admin_bus(
    bus_id: uuid.UUID,
    body: BusUpdate,
    session: AsyncSession = Depends(get_db_session),
    user: Account = Depends(office),
):
    b = await session.get(Bus, bus_id)
    if not b:
        raise service.err(404, "NOT_FOUND")
    for k, v in body.model_dump(exclude_unset=True).items():
        setattr(b, k, v)
    service.record_audit(service.as_uuid(user.id), "bus_updated", "operations", b.plate_number)
    await session.commit()
    return {"id": str(b.id)}


@router.get("/admin/drivers")
async def get_admin_drivers(
    session: AsyncSession = Depends(get_db_session),
    user: Account = Depends(office),
):
    ds = (await session.scalars(select(Driver).order_by(Driver.full_name))).all()
    return {
        "items": [
            {
                "id": str(d.id),
                "name": person_name(d.full_name, getattr(d, "name_ar", None)),
                "phone": d.phone_number,
                "license_number": d.license_number,
                "is_active": d.is_active,
            }
            for d in ds
        ],
        "total": len(ds),
    }


@router.post("/admin/drivers", status_code=201, dependencies=[csrf])
async def post_admin_driver(
    body: DriverIn,
    session: AsyncSession = Depends(get_db_session),
    user: Account = Depends(office),
):
    if await session.scalar(select(Driver.id).where(Driver.license_number == body.license_number)):
        raise service.err(409, "CONFLICT", "license number already exists")
    d = Driver(
        full_name=body.full_name,
        phone_number=body.phone_number,
        license_number=body.license_number,
        user_id=body.user_id,
    )
    session.add(d)
    service.record_audit(service.as_uuid(user.id), "driver_created", "operations", body.license_number)
    await session.commit()
    return {"id": str(d.id)}


@router.patch("/admin/drivers/{driver_id}", dependencies=[csrf])
async def patch_admin_driver(
    driver_id: uuid.UUID,
    body: DriverUpdate,
    session: AsyncSession = Depends(get_db_session),
    user: Account = Depends(office),
):
    d = await session.get(Driver, driver_id)
    if not d:
        raise service.err(404, "NOT_FOUND")
    for k, v in body.model_dump(exclude_unset=True).items():
        setattr(d, k, v)
    service.record_audit(service.as_uuid(user.id), "driver_updated", "operations", d.license_number)
    await session.commit()
    return {"id": str(d.id)}


@router.post("/admin/assignments", status_code=201, dependencies=[csrf])
async def post_admin_assignment(
    body: AssignmentIn,
    session: AsyncSession = Depends(get_db_session),
    user: Account = Depends(office),
):
    await service._get_line(session, body.line_id)
    if not await session.get(Bus, body.bus_id):
        raise service.err(404, "NOT_FOUND", "bus not found")
    a = LineAssignment(
        line_id=body.line_id,
        bus_id=body.bus_id,
        driver_id=body.driver_id,
        supervisor_user_id=body.supervisor_user_id,
        supervisor_user_ids=[str(body.supervisor_user_id)] if body.supervisor_user_id else [],
        starts_on=body.starts_on or cairo_today(),
    )
    session.add(a)
    service.record_audit(service.as_uuid(user.id), "assignment_created", "operations", str(body.line_id))
    await session.commit()
    return {"id": str(a.id)}


@router.get("/admin/timetable")
async def get_admin_timetable(
    session: AsyncSession = Depends(get_db_session),
    lang: str = Depends(get_lang),
    user: Account = Depends(office),
):
    return await service.timetable(session, lang)


@router.put("/admin/timetable/return-time", dependencies=[csrf])
async def put_return_time(
    body: ReturnTimeIn,
    session: AsyncSession = Depends(get_db_session),
    lang: str = Depends(get_lang),
    user: Account = Depends(office),
):
    return await service.set_return_time(session, user, body, lang)


# ---- Replacement (transport_admin ONLY; super_admin gets 403) ----
@router.get("/admin/trips/{trip_id}/replacement-options")
async def get_replacement_options(
    trip_id: uuid.UUID,
    session: AsyncSession = Depends(get_db_session),
    lang: str = Depends(get_lang),
    user: Account = Depends(transport_only),
):
    return await service.replacement_options(session, trip_id, lang)


@router.post("/admin/trips/{trip_id}/replacement", status_code=201, dependencies=[csrf])
async def post_replacement(
    trip_id: uuid.UUID,
    body: ReplacementIn,
    session: AsyncSession = Depends(get_db_session),
    user: Account = Depends(transport_only),
    key: Optional[str] = Depends(idempotency_key),
):
    uid = service.as_uuid(user.id)
    return await service.run_idempotent(
        session,
        uid,
        key,
        f"POST /admin/trips/{trip_id}/replacement",
        lambda: service.replace_on_trip(session, user, trip_id, body),
    )


# ---- Bus Company Portal (Abu El Hol) ----
@router.get("/bus-company/fleet")
async def get_bus_company_fleet(
    session: AsyncSession = Depends(get_db_session),
    user: Account = Depends(bus_company_view),
):
    return await service.bus_company_fleet(session, service.as_uuid(user.id) if user.role == "bus_company" else None)


@router.get("/bus-company/requests")
async def get_bus_company_requests(
    status: Optional[str] = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    session: AsyncSession = Depends(get_db_session),
    user: Account = Depends(bus_company_view),
):
    return await service.bus_company_requests(session, user.role, status, page, page_size)


@router.get("/bus-company/requests/{event_id}")
async def get_bus_company_request(
    event_id: uuid.UUID,
    session: AsyncSession = Depends(get_db_session),
    user: Account = Depends(bus_company_view),
):
    return await service.bus_company_request_detail(session, user.role, event_id)


@router.post("/bus-company/requests/{event_id}/reply", dependencies=[csrf])
async def post_bus_company_reply(
    event_id: uuid.UUID,
    body: BusCompanyReplyIn,
    session: AsyncSession = Depends(get_db_session),
    user: Account = Depends(bus_company_only),
):
    return await service.bus_company_reply(session, user, event_id, body)


def _license_state(expires_on: date) -> str:
    remaining = (expires_on - cairo_today()).days
    return "expired" if remaining < 0 else "expiring" if remaining <= 30 else "ok"


def _bus_company_driver_out(driver: Driver) -> dict:
    return {
        "driver_id": str(driver.id),
        "name": person_name(driver.name_en or driver.full_name, getattr(driver, "name_ar", None)),
        "name_ar": driver.name_ar or driver.full_name,
        "name_en": driver.name_en or driver.full_name,
        "phone": driver.phone_number,
        "license_number": driver.license_number,
        "license_expires_on": driver.license_expires_on,
        "license_state": _license_state(driver.license_expires_on) if driver.license_expires_on else "expired",
        "updated_by_company_at": driver.updated_by_company_at,
    }


@router.post("/bus-company/drivers", status_code=201, dependencies=[csrf])
async def post_bus_company_driver(
    body: BusCompanyDriverIn,
    session: AsyncSession = Depends(get_db_session),
    user: Account = Depends(bus_company_only),
    key: str = Header(alias="Idempotency-Key", min_length=1),
):
    duplicate = await session.scalar(select(Driver.id).where(
        or_(Driver.phone_number == body.phone, Driver.license_number == body.license_number)
    ))
    if duplicate:
        raise service.err(409, "PHONE_TAKEN", "Phone or license number is already used")
    driver = Driver(
        full_name=body.name_en,
        company_account_id=user.id,
        name_ar=body.name_ar,
        name_en=body.name_en,
        phone_number=body.phone,
        license_number=body.license_number,
        license_expires_on=body.license_expires_on,
        updated_by_company_at=utcnow(),
    )
    session.add(driver)
    await write_audit(session,actor_id=service.as_uuid(user.id),action="driver_added",area="bus_company",target=body.license_number)
    await session.commit()
    await session.refresh(driver)
    return _bus_company_driver_out(driver)


@router.patch("/bus-company/drivers/{driver_id}", dependencies=[csrf])
async def patch_bus_company_driver(
    driver_id: uuid.UUID,
    body: BusCompanyDriverIn,
    session: AsyncSession = Depends(get_db_session),
    user: Account = Depends(bus_company_only),
    key: str = Header(alias="Idempotency-Key", min_length=1),
):
    driver = await session.get(Driver, driver_id)
    if not driver:
        raise service.err(404, "DRIVER_NOT_FOUND")
    if driver.company_account_id != user.id:
        raise service.err(404, "DRIVER_NOT_FOUND")
    duplicate = await session.scalar(select(Driver.id).where(
        or_(Driver.phone_number == body.phone, Driver.license_number == body.license_number), Driver.id != driver.id
    ))
    if duplicate:
        raise service.err(409, "PHONE_TAKEN", "Phone or license number is already used")
    driver.full_name = body.name_en
    driver.name_ar = body.name_ar
    driver.name_en = body.name_en
    driver.phone_number = body.phone
    driver.license_number = body.license_number
    driver.license_expires_on = body.license_expires_on
    driver.updated_by_company_at = utcnow()
    await write_audit(session,actor_id=service.as_uuid(user.id),action="driver_updated",area="bus_company",target=body.license_number)
    await session.commit()
    await session.refresh(driver)
    return _bus_company_driver_out(driver)


@router.put("/bus-company/buses/{bus_id}/driver", dependencies=[csrf])
async def put_bus_company_bus_driver(
    bus_id: uuid.UUID,
    body: BusCompanyDriverAssignment,
    session: AsyncSession = Depends(get_db_session),
    user: Account = Depends(bus_company_only),
    key: str = Header(alias="Idempotency-Key", min_length=1),
):
    bus = await session.get(Bus, bus_id)
    if not bus or bus.owner.value != "abu_el_hol":
        raise service.err(404, "BUS_NOT_FOUND")
    driver = await session.get(Driver, body.driver_id)
    if not driver:
        raise service.err(404, "DRIVER_NOT_FOUND")
    if driver.company_account_id != user.id:
        raise service.err(422, "DRIVER_NOT_SPARE")
    assignment = await session.scalar(select(LineAssignment).where(
        LineAssignment.bus_id == bus.id, LineAssignment.is_active.is_(True)
    ))
    # A current driver can be replaced only with an unassigned spare; the bus and its line stay in place.
    assigned_elsewhere = await session.scalar(select(LineAssignment.id).where(
        LineAssignment.driver_id == driver.id, LineAssignment.is_active.is_(True), LineAssignment.bus_id != bus.id
    ))
    bus_assigned_elsewhere = await session.scalar(select(Bus.id).where(
        Bus.default_driver_id == driver.id, Bus.id != bus.id, Bus.is_active.is_(True)
    ))
    if assigned_elsewhere or bus_assigned_elsewhere:
        raise service.err(422, "DRIVER_NOT_SPARE")
    busy_ids = [driver.id] + ([bus.default_driver_id] if bus.default_driver_id else [])
    busy = await session.scalar(select(TripReplacement.id).join(
        Trip, Trip.id == TripReplacement.trip_id
    ).where(
        Trip.service_date == cairo_today(),
        or_(TripReplacement.old_driver_id.in_(busy_ids), TripReplacement.new_driver_id.in_(busy_ids)),
    ))
    if busy:
        raise service.err(409, "DRIVER_BUSY")
    old_driver_id = bus.default_driver_id
    bus.default_driver_id = driver.id
    bus.is_spare = False
    if assignment:
        assignment.driver_id = driver.id
    if old_driver_id and old_driver_id != driver.id:
        old = await session.get(Driver, old_driver_id)
        if old:
            old_assignment = await session.scalar(select(LineAssignment).where(
                LineAssignment.driver_id == old.id, LineAssignment.is_active.is_(True)
            ))
            if old_assignment:
                old_assignment.driver_id = None
    await write_audit(session,actor_id=service.as_uuid(user.id),action="bus_driver_changed",area="bus_company",target=bus.plate_number)
    await session.commit()
    return await service.bus_company_fleet(session)
