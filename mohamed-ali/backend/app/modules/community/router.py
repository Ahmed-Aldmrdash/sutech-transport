from __future__ import annotations
from datetime import date, datetime, time, timedelta, timezone
from typing import Literal
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo
from fastapi import APIRouter, Depends, Header, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from app.db.session import get_db_session
from app.common.audit import write_audit
from app.common.i18n import person_name, request_lang
from app.modules.auth.dependencies import get_current_account, require_operation, require_roles, require_same_origin
from app.modules.auth.models import Account
from app.modules.auth.service import normalize_identifier
from app.modules.operations.models import Bus, BusEventRequest, BusType, Driver, EventRequestStatus, Line, Stop, cairo_today
from app.modules.subscriptions.router import Request, RequestKind, RequestStatus, Subscription, Term
from app.modules.community.models import (
    Announcement, ComplaintForward, DisciplineRecord, EventRegistrationWindow,
    EventStudentRegistration, Notification,
)

router = APIRouter(tags=["users-notifications-announcements-discipline-events"])

VALID_ROLES = {
    "super_admin", "transport_admin", "finance", "clinic", "student_affairs", "secretary_general",
    "bus_company", "driver", "supervisor", "student", "parent", "hse", "registration", "employee",
}
STAFF_PREFIX = {
    "super_admin":"ADM", "transport_admin":"TRN", "finance":"FIN", "clinic":"CLN",
    "student_affairs":"STA", "secretary_general":"SG", "bus_company":"BUS",
    "hse":"HSE", "registration":"REG", "employee":"EMP",
}
PHONE_PREFIX = ("010", "011", "012", "015")
OFFICE_ROLES = (
    "transport_admin", "finance", "clinic", "student_affairs", "secretary_general",
    "bus_company", "hse", "registration", "super_admin",
)

class UserCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    name_ar: str | None = Field(..., min_length=1, max_length=200)
    phone: str = Field(pattern=r"^01[0125]\d{8}$")
    role: str

class UserUpdate(BaseModel):
    active: bool | None = None
    role: str | None = None

class AnnouncementCreate(BaseModel):
    kind: Literal["official", "service_change"]
    line_id: UUID | None
    title_ar: str = Field(min_length=5, max_length=120)
    title_en: str = Field(min_length=5, max_length=120)
    body_ar: str = Field(min_length=10, max_length=1000)
    body_en: str = Field(min_length=10, max_length=1000)

class DisciplineCreate(BaseModel):
    action: Literal["warning", "suspension", "ban"]
    reason: str = Field(min_length=5, max_length=300)
    ends_on: date | None

class DisciplineLift(BaseModel):
    note: str = Field(min_length=5, max_length=300)

class EventRegistrationOpen(BaseModel):
    closes_at: datetime
    places: int = Field(gt=0)

class EventCreate(BaseModel):
    kind: Literal["military_education", "open_day", "competition", "field_trip", "sports", "other"]
    title: str = Field(min_length=3, max_length=80)
    event_date: date
    departs_at: time
    returns_at: time | None
    pickup: str = Field(min_length=3, max_length=120)
    destination: str = Field(min_length=3, max_length=120)
    students_count: int = Field(gt=0, le=2000)
    bus_type: BusType
    buses_requested: int = Field(gt=0, le=30)
    note: str | None = Field(max_length=500)

class EventCancel(BaseModel):
    reason: str = Field(min_length=5, max_length=500)

class EventStudentRegister(BaseModel):
    phone: str = Field(pattern=r"^01[0125]\d{8}$")
    note: str | None = Field(max_length=300)

class ForwardReply(BaseModel):
    note: str = Field(min_length=5, max_length=1000)

def fail(status: int, code: str, message: str):
    raise HTTPException(status_code=status, detail={"code": code, "message": message})

def mask_phone(phone: str) -> str:
    return phone[:3] + "****" + phone[-3:]

def _event_starts_at_utc(event: BusEventRequest) -> datetime:
    return datetime.combine(event.event_date, event.departs_at, tzinfo=ZoneInfo("Africa/Cairo")).astimezone(timezone.utc)

async def _event_out(session: AsyncSession, event: BusEventRequest) -> dict:
    owner = await session.get(Account, event.requested_by_user_id)
    reply_author = await session.get(Account, event.company_reply_by) if event.company_reply_by else None
    cancel_author = await session.get(Account, event.cancelled_by) if event.cancelled_by else None
    reply_buses = []
    if event.company_reply_bus_ids:
        for bus_id in event.company_reply_bus_ids:
            try:
                bus = await session.get(Bus, UUID(str(bus_id)))
            except ValueError:
                bus = None
            if bus:
                driver = await session.get(Driver, bus.default_driver_id) if bus.default_driver_id else None
                reply_buses.append({"bus_id":str(bus.id),"plate":bus.plate_number,"bus_type":bus.bus_type.value,
                    "seats":bus.capacity,"driver_name":person_name(driver.full_name, getattr(driver, "name_ar", None)) if driver else "","driver_phone":driver.phone_number if driver else ""})
    is_past = event.event_date < cairo_today()
    allowed = ["cancel"] if not is_past and event.status != EventRequestStatus.cancelled else []
    return {"event_id":str(event.id),"reference":event.reference,"kind":event.kind,"title":event.title,
        "event_date":event.event_date,"departs_at":event.departs_at.strftime("%H:%M"),
        "returns_at":event.returns_at.strftime("%H:%M") if event.returns_at else None,"pickup":event.pickup,
        "destination":event.destination,"students_count":event.students_count,"bus_type":event.bus_type.value,
        "buses_requested":event.buses_requested,"seats_requested":event.seats_requested,"note":event.note,
        "status":event.status.value,"is_past":is_past,"requested_by_name":person_name(owner.name, getattr(owner, "name_ar", None)) if owner else "",
        "created_at":event.created_at,"company_reply":{"buses":reply_buses,"note":event.company_reply_note,
            "by_name":person_name(reply_author.name, getattr(reply_author, "name_ar", None)) if reply_author else "","at":event.company_reply_at} if event.company_reply_at else None,
        "cancellation":{"reason":event.cancellation_reason or "","by_name":person_name(cancel_author.name, getattr(cancel_author, "name_ar", None)) if cancel_author else "","at":event.cancelled_at}
            if event.cancelled_at else None,"allowed_actions":allowed}


@router.get("/admin/events", operation_id="events.list")
async def admin_events_list(status: str | None = None, page: int = Query(1, ge=1),
                            page_size: int = Query(20, ge=1, le=100),
                            session: AsyncSession = Depends(get_db_session),
                            _: Account = Depends(require_operation("events.list"))):
    query = select(BusEventRequest)
    if status:
        try:
            query = query.where(BusEventRequest.status == EventRequestStatus(status))
        except ValueError:
            fail(422, "VALIDATION_ERROR", "Unknown event status")
    total = await session.scalar(select(func.count()).select_from(query.subquery()))
    rows = list((await session.scalars(query.order_by(BusEventRequest.event_date.asc(), BusEventRequest.created_at.desc())
        .offset((page - 1) * page_size).limit(page_size))).all())
    counts = {s.value: n for s, n in (await session.execute(
        select(BusEventRequest.status, func.count()).group_by(BusEventRequest.status)
    )).all()}
    return {"items":[await _event_out(session, row) for row in rows], "total":total or 0,
        "counts":{s.value:counts.get(s.value,0) for s in EventRequestStatus}}


@router.post("/admin/events", status_code=201, operation_id="events.create", dependencies=[Depends(require_same_origin)])
async def admin_event_create(body: EventCreate, session: AsyncSession = Depends(get_db_session),
                             actor: Account = Depends(require_operation("events.create")),
                             key: str = Header(alias="Idempotency-Key", min_length=1)):
    if body.event_date < cairo_today():
        fail(422, "EVENT_DATE_INVALID", "Event date must not be in the past")
    row = BusEventRequest(reference=f"EVT-{cairo_today():%Y%m%d}-{uuid4().hex[:8].upper()}",
        kind=body.kind, title=body.title, event_date=body.event_date, departs_at=body.departs_at,
        returns_at=body.returns_at, pickup=body.pickup, destination=body.destination,
        students_count=body.students_count, bus_type=body.bus_type, buses_requested=body.buses_requested,
        seats_requested=body.buses_requested * {"minibus":21,"coaster":28,"midibus":33,"large_bus":50}[body.bus_type.value],
        note=body.note, status=EventRequestStatus.waiting_company,
        requested_by_user_id=actor.id)
    session.add(row); await session.flush()
    await write_audit(session,actor_id=actor.id,action="event_created",area="events",target=str(row.id),detail=row.reference)
    await session.commit(); await session.refresh(row)
    return await _event_out(session, row)


@router.get("/admin/events/{event_id}", operation_id="events.get")
async def admin_event_get(event_id: UUID, session: AsyncSession = Depends(get_db_session),
                          _: Account = Depends(require_operation("events.get"))):
    row = await session.get(BusEventRequest, event_id)
    if not row: fail(404, "EVENT_NOT_FOUND", "Event not found")
    return await _event_out(session, row)


@router.post("/admin/events/{event_id}/cancel", operation_id="events.cancel", dependencies=[Depends(require_same_origin)])
async def admin_event_cancel(event_id: UUID, body: EventCancel, session: AsyncSession = Depends(get_db_session),
                             actor: Account = Depends(require_operation("events.cancel")),
                             key: str = Header(alias="Idempotency-Key", min_length=1)):
    row = await session.scalar(select(BusEventRequest).where(BusEventRequest.id == event_id).with_for_update())
    if not row: fail(404, "EVENT_NOT_FOUND", "Event not found")
    if row.status == EventRequestStatus.cancelled: fail(409, "EVENT_CANCELLED", "Event is already cancelled")
    if row.event_date < cairo_today(): fail(409, "EVENT_ALREADY_PASSED", "Past events cannot be cancelled")
    row.status = EventRequestStatus.cancelled
    row.cancellation_reason = body.reason
    row.cancelled_by = actor.id
    row.cancelled_at = datetime.now(timezone.utc)
    window = await session.scalar(select(EventRegistrationWindow).where(EventRegistrationWindow.event_id == row.id))
    if window:
        window.is_open = False
        window.closed_reason = "event_cancelled"
    registered = (await session.scalars(select(EventStudentRegistration.student_id).where(
        EventStudentRegistration.event_id == row.id))).all()
    for student_id in registered:
        await _notify(session, student_id, "event_registration", "أُلغيت فعالية",
                      f"أُلغيت حافلات «{row.title}»: {body.reason}", "events")
    await write_audit(session,actor_id=actor.id,action="event_cancelled",area="events",target=str(row.id),detail=body.reason)
    await session.commit(); await session.refresh(row)
    return await _event_out(session, row)

async def _account(session: AsyncSession, user_id: UUID) -> Account:
    a = await session.get(Account, user_id)
    if not a: fail(404, "USER_NOT_FOUND", "User not found")
    return a

async def _notify(session: AsyncSession, account_id: UUID, kind: str, title: str, body: str, target: str | None = None, target_id: str | None = None):
    session.add(Notification(account_id=account_id, kind=kind, title=title, body=body, link_target=target, link_id=target_id))

async def _discipline(session: AsyncSession, student_id: UUID) -> dict:
    rows = list((await session.scalars(select(DisciplineRecord).where(
        DisciplineRecord.student_id == student_id).order_by(DisciplineRecord.created_at.desc()))).all())
    today = date.today()
    in_force = [r for r in rows if r.lifted_at is None and r.starts_on <= today and (r.ends_on is None or r.ends_on >= today)]
    standing = "banned" if any(r.action == "ban" for r in in_force) else "suspended" if any(r.action == "suspension" for r in in_force) else "warned" if any(r.action == "warning" for r in in_force) else "good"
    suspended_until = max((r.ends_on for r in in_force if r.action == "suspension" and r.ends_on), default=None)
    return {"standing": standing, "warnings": sum(1 for r in rows if r.action == "warning" and r.lifted_at is None),
        "suspended_until": suspended_until, "records": [{
            "record_id": str(r.id), "action": r.action, "reason": r.reason, "starts_on": r.starts_on,
            "ends_on": r.ends_on, "in_force": r in in_force, "by_name": person_name(*(lambda a: (a.name, a.name_ar))(await _account(session, r.created_by))),
            "created_at": r.created_at, "lifted_at": r.lifted_at,
            "lifted_by_name": (lambda a: person_name(a.name, getattr(a, "name_ar", None)))(await _account(session, r.lifted_by)) if r.lifted_by else None,
            "lift_note": r.lift_note,
        } for r in rows]}

@router.get("/admin/users", operation_id="admin.users.list")
async def users_list(q: str | None = None, role: str | None = None, session: AsyncSession = Depends(get_db_session),
                     actor: Account = Depends(require_operation("admin.users.list")), lang: str = Header(default="en", alias="Accept-Language")):
    # The users page manages office accounts only: riders, guardians, crew and employees live elsewhere.
    stmt = select(Account).where(Account.role.in_(OFFICE_ROLES))
    if q: stmt = stmt.where(or_(Account.name.ilike(f"%{q}%"), Account.identifier.ilike(f"%{q}%"), Account.phone.ilike(f"%{q}%")))
    if role: stmt = stmt.where(Account.role == role)
    accounts = list((await session.scalars(stmt.order_by(Account.created_at.desc(), Account.name))).all())
    counts = {r: n for r, n in (await session.execute(select(Account.role, func.count()).where(Account.role.in_(OFFICE_ROLES)).group_by(Account.role))).all()}
    return {"items":[{"user_id":str(a.id),"identifier":a.identifier,"name":a.name_ar if lang.startswith("ar") and a.name_ar else a.name,
        "role":a.role,"masked_phone":mask_phone(a.phone),"active":a.is_active,"is_you":a.id==actor.id,"added_at":a.created_at} for a in accounts],
        "counts":counts}

@router.post("/admin/users", status_code=201, operation_id="admin.users.create", dependencies=[Depends(require_same_origin)])
async def users_create(body: UserCreate, session: AsyncSession = Depends(get_db_session),
                       actor: Account = Depends(require_operation("admin.users.create")),
                       key: str | None = Header(default=None, alias="Idempotency-Key")):
    if body.role not in VALID_ROLES - {"student","parent","driver","supervisor"}: fail(422,"VALIDATION_ERROR","Unsupported staff role")
    if not body.phone.startswith(PHONE_PREFIX): fail(422,"VALIDATION_ERROR","Phone number is invalid")
    prior = await session.scalar(select(Account).where(Account.phone == body.phone))
    if prior: fail(409,"PHONE_TAKEN","Phone number is already in use")
    prefix = STAFF_PREFIX[body.role]
    used = list((await session.scalars(select(Account.identifier).where(Account.identifier.like(prefix+"-%")))).all())
    nums = [int(v.rsplit("-",1)[1]) for v in used if v.rsplit("-",1)[-1].isdigit()]
    identifier = f"{prefix}-{max([1000,*nums])+1}"
    a = Account(identifier=identifier, identifier_key=normalize_identifier(identifier), phone=body.phone,
        name=body.name.strip(), name_ar=(body.name_ar or body.name).strip(), role=body.role, is_active=True)
    session.add(a); await session.flush()
    await write_audit(session,actor_id=actor.id,action="user_created",area="users",target=str(a.id),detail=a.role)
    await session.commit(); await session.refresh(a)
    return {"user_id":str(a.id),"identifier":a.identifier,"name":a.name_ar,"role":a.role,
        "masked_phone":mask_phone(a.phone),"active":a.is_active,"is_you":False,"added_at":a.created_at}

@router.patch("/admin/users/{user_id}", operation_id="admin.users.update", dependencies=[Depends(require_same_origin)])
async def users_update(user_id: UUID, body: UserUpdate, session: AsyncSession = Depends(get_db_session),
                       actor: Account = Depends(require_operation("admin.users.update")),
                       key: str | None = Header(default=None, alias="Idempotency-Key")):
    a = await _account(session,user_id)
    if a.id == actor.id: fail(409,"CANNOT_CHANGE_SELF","Ask another super admin")
    if body.role is not None and body.role not in VALID_ROLES: fail(422,"VALIDATION_ERROR","Unknown role")
    if a.role == "super_admin" and a.is_active and (body.active is False or body.role not in (None,"super_admin")):
        n = await session.scalar(select(func.count()).select_from(Account).where(Account.role=="super_admin", Account.is_active.is_(True)))
        if n <= 1: fail(409,"LAST_SUPER_ADMIN","At least one active super admin must remain")
    if body.role is not None: a.role=body.role
    if body.active is not None: a.is_active=body.active
    await write_audit(session,actor_id=actor.id,action="user_updated",area="users",target=str(a.id),
        detail=f"role={a.role}; active={a.is_active}")
    await session.commit(); await session.refresh(a)
    return {"user_id":str(a.id),"identifier":a.identifier,"name":a.name_ar or a.name,"role":a.role,
        "masked_phone":mask_phone(a.phone),"active":a.is_active,"is_you":a.id==actor.id,"added_at":a.created_at}

@router.get("/admin/students", operation_id="ops.students")
async def students_list(q: str | None = None, line_id: UUID | None = None,
                        standing: Literal["good", "warned", "suspended", "banned"] | None = None,
                        rider_type: Literal["student", "employee"] | None = None,
                        page: int = Query(1,ge=1), page_size: int = Query(25,ge=1,le=100),
                        session: AsyncSession = Depends(get_db_session),
                        _: Account = Depends(require_operation("ops.students"))):
    term=await session.scalar(select(Term).where(Term.is_current.is_(True)).limit(1))
    if not term:
        return {"items":[],"total":0,"page":page,"page_size":page_size}
    stmt=select(Account,Subscription).join(Subscription,Subscription.user_id==Account.id).where(
        Account.role.in_(["student","employee"]),Subscription.term_id==term.id)
    if q: stmt=stmt.where(or_(Account.name.ilike(f"%{q}%"),Account.name_ar.ilike(f"%{q}%"),Account.identifier.ilike(f"%{q}%")))
    if line_id: stmt=stmt.where(Subscription.line_id==line_id)
    if rider_type: stmt=stmt.where(Account.role==rider_type)
    rows=list((await session.execute(stmt.order_by(Account.name,Account.identifier,Subscription.created_at.desc()))).all())
    latest_by_account={}
    for account,subscription in rows:
        latest_by_account.setdefault(account.id,(account,subscription))
    items=[]
    for account,subscription in latest_by_account.values():
        line_out=None
        stop_name=None
        if subscription:
            line=await session.get(Line,subscription.line_id)
            stop=await session.get(Stop,subscription.stop_id)
            if line:
                line_out={"line_id":str(line.id),"code":line.code,"name":line.en_name if request_lang()=="en" and line.en_name else line.ar_name}
            stop_name=(stop.en_name if request_lang()=="en" and stop.en_name else stop.ar_name) if stop else None
        standing_value=(await _discipline(session,account.id))["standing"]
        if standing and standing != standing_value:
            continue
        items.append({"student_id":str(account.id),"rider_type":account.role,"identifier":account.identifier,
            "name":person_name(account.name,account.name_ar),"line":line_out,"stop_name":stop_name,
            "subscription_status":subscription.status.value,"standing":standing_value})
    total=len(items)
    items=items[(page-1)*page_size:page*page_size]
    return {"items":items,"total":total,"page":page,"page_size":page_size}

@router.get("/admin/students/{student_id}", operation_id="ops.student")
async def student_detail(student_id: UUID, session: AsyncSession = Depends(get_db_session),
                         viewer: Account = Depends(require_operation("ops.student")),
                         lang: str = Header(default="ar", alias="Accept-Language")):
    from app.modules.operations.models import RiderState, Trip, TripDirection, TripRider
    from app.modules.subscriptions.router import ComplaintCategory, GuardianStudentLink

    a=await _account(session,student_id)
    if a.role not in {"student","employee"}: fail(404,"STUDENT_NOT_FOUND","Student not found")
    arabic=lang.lower().startswith("ar")
    term=await session.scalar(select(Term).where(Term.is_current.is_(True)).limit(1))
    sub=await session.scalar(select(Subscription).where(Subscription.user_id==a.id,Subscription.term_id==term.id)
        .order_by(Subscription.created_at.desc()).limit(1)) if term else None
    line=await session.get(Line,sub.line_id) if sub else None
    stop=await session.get(Stop,sub.stop_id) if sub and sub.stop_id else None

    guardian=None
    if a.role=="student":
        linked=await session.scalar(select(Account).join(GuardianStudentLink,GuardianStudentLink.guardian_account_id==Account.id)
            .where(GuardianStudentLink.student_account_id==a.id).limit(1))
        if linked:
            guardian={"name":linked.name_ar if arabic and linked.name_ar else linked.name,"phone":linked.phone,"has_account":True}
        elif a.guardian_name:
            guardian={"name":a.guardian_name_ar if arabic and a.guardian_name_ar else a.guardian_name,"phone":None,"has_account":False}

    # This term's morning trips so far.
    counts={state:0 for state in RiderState}
    if term:
        rows=(await session.execute(select(TripRider.state,func.count()).join(Trip,Trip.id==TripRider.trip_id).where(
            TripRider.student_id==a.id,Trip.direction==TripDirection.outbound,
            Trip.service_date>=term.starts_on,Trip.service_date<=cairo_today()).group_by(TripRider.state))).all()
        for state,n in rows: counts[state]=n

    handles_requests=viewer.role!="student_affairs"
    def handled_by_transport(r: Request) -> bool:
        if r.kind==RequestKind.refund or r.kind==RequestKind.model_permit: return False
        return not (r.kind==RequestKind.complaint and r.category==ComplaintCategory.payment)
    requests=list((await session.scalars(select(Request).where(Request.student_id==a.id).order_by(Request.created_at.desc()))).all())

    return {"student_id":str(a.id),"rider_type":a.role,"identifier":a.identifier,
        "name":a.name_ar if arabic and a.name_ar else a.name,
        "line":{"line_id":str(line.id),"code":line.code,"name":line.ar_name if arabic else (line.en_name or line.ar_name)} if line else None,
        "stop_name":(stop.ar_name if arabic else (stop.en_name or stop.ar_name)) if stop else None,
        "subscription_status":sub.status.value if sub else None,
        "standing":(await _discipline(session,a.id))["standing"],
        "faculty":(a.faculty_ar if arabic and a.faculty_ar else a.faculty),"level":a.level,"phone":a.phone,
        "pickup_time":stop.pickup_time.strftime("%H:%M") if stop and stop.pickup_time else None,
        "guardian":guardian,
        "trips":{"rode":counts[RiderState.boarded]+counts[RiderState.checked_out],
            "not_going":counts[RiderState.not_going],"absent":counts[RiderState.absent]},
        "requests":[{"request_id":str(r.id),"reference":r.reference,
            "kind":"line_change" if r.kind.value=="change_line" else r.kind.value,"status":r.status.value,
            "received_at":r.created_at,"handled_here":handles_requests and handled_by_transport(r)} for r in requests]}

@router.post("/admin/announcements", status_code=201, operation_id="announcements.create", dependencies=[Depends(require_same_origin)])
async def announcement_create(body: AnnouncementCreate, session: AsyncSession=Depends(get_db_session),
                              actor: Account=Depends(require_operation("announcements.create")),
                              lang: str=Header(default="en",alias="Accept-Language")):
    row=Announcement(kind=body.kind,line_id=body.line_id,title_ar=body.title_ar,title_en=body.title_en,
        body_ar=body.body_ar,body_en=body.body_en,published_by=actor.id)
    session.add(row); await session.flush()
    # Riders hear it (only the line's riders when it names a line), and so do their guardians.
    riders_q = select(Subscription.user_id).join(Account, Account.id == Subscription.user_id).where(
        Subscription.status == "active", Account.is_active.is_(True), Account.role.in_(["student", "employee"]))
    if body.line_id:
        riders_q = riders_q.where(Subscription.line_id == body.line_id)
    riders = set((await session.scalars(riders_q.distinct())).all())
    guardians = set()
    for rider in riders:
        guardians.update((await session.execute(
            text("SELECT guardian_account_id FROM guardian_student_links WHERE student_account_id = :s"), {"s": str(rider)}
        )).scalars().all())
    for account_id in riders | guardians:
        await _notify(session,account_id,"announcement",body.title_ar,body.body_ar,"announcements",str(row.id))
    await write_audit(session,actor_id=actor.id,action="announcement_published",area="announcements",target=str(row.id),detail=row.kind)
    await session.commit()
    return {"announcement_id":str(row.id),"kind":row.kind,"title":row.title_ar if lang.startswith("ar") else row.title_en,
        "body":row.body_ar if lang.startswith("ar") else row.body_en,"line":await _announcement_line(session,row.line_id,lang),"published_at":row.published_at}

@router.get("/announcements", operation_id="announcements.list")
async def announcements_list(kind: str | None = None,page: int=Query(1,ge=1),page_size:int=Query(20,ge=1,le=100),
                            session:AsyncSession=Depends(get_db_session), actor:Account=Depends(require_operation("announcements.list")),
                            lang:str=Header(default="en",alias="Accept-Language")):
    stmt=select(Announcement).where(Announcement.is_active.is_(True))
    if kind: stmt=stmt.where(Announcement.kind==kind)
    if actor.role in ("student","employee"):
        # A rider sees the notices for everyone and the ones for their own line.
        my_lines=select(Subscription.line_id).where(Subscription.user_id==actor.id,Subscription.status=="active")
        stmt=stmt.where(or_(Announcement.line_id.is_(None),Announcement.line_id.in_(my_lines)))
    total=await session.scalar(select(func.count()).select_from(stmt.subquery()))
    rows=list((await session.scalars(stmt.order_by(Announcement.published_at.desc()).offset((page-1)*page_size).limit(page_size))).all())
    return {"items":[{"announcement_id":str(r.id),"kind":r.kind,"title":r.title_ar if lang.startswith("ar") else r.title_en,
        "body":r.body_ar if lang.startswith("ar") else r.body_en,"line":await _announcement_line(session,r.line_id,lang),"published_at":r.published_at} for r in rows],"total":total or 0}


async def _announcement_line(session: AsyncSession, line_id: UUID | None, lang: str) -> dict | None:
    if not line_id:
        return None
    line = await session.get(Line, line_id)
    if not line:
        return None
    return {"line_id": str(line.id), "code": line.code,
            "name": line.en_name if lang.startswith("en") and line.en_name else line.ar_name}

@router.get("/notifications", operation_id="notifications.list")
async def notifications_list(page:int=Query(1,ge=1),page_size:int=Query(20,ge=1,le=100),
                             session:AsyncSession=Depends(get_db_session),actor:Account=Depends(require_operation("notifications.list"))):
    rows=list((await session.scalars(select(Notification).where(Notification.account_id==actor.id)
        .order_by(Notification.created_at.desc()).offset((page-1)*page_size).limit(page_size))).all())
    total=await session.scalar(select(func.count()).select_from(Notification).where(Notification.account_id==actor.id))
    unread=await session.scalar(select(func.count()).select_from(Notification).where(Notification.account_id==actor.id,Notification.read_at.is_(None)))
    return {"items":[{"notification_id":str(n.id),"kind":n.kind,"title":n.title,"body":n.body,"created_at":n.created_at,
        "read_at":n.read_at,"link":{"target":n.link_target,"id":n.link_id} if n.link_target else None} for n in rows],
        "total":total or 0,"unread_count":unread or 0}

@router.post("/notifications/read-all",operation_id="notifications.markAllRead",dependencies=[Depends(require_same_origin)])
async def notifications_read_all(session:AsyncSession=Depends(get_db_session),actor:Account=Depends(require_operation("notifications.markAllRead"))):
    await session.execute(Notification.__table__.update().where(Notification.account_id==actor.id,Notification.read_at.is_(None)).values(read_at=datetime.now(timezone.utc)))
    await session.commit()
    n=await session.scalar(select(func.count()).select_from(Notification).where(Notification.account_id==actor.id,Notification.read_at.is_(None)))
    return {"unread_count":n or 0}

@router.post("/notifications/{notification_id}/read",operation_id="notifications.markRead",dependencies=[Depends(require_same_origin)])
async def notification_read(notification_id:UUID,session:AsyncSession=Depends(get_db_session),actor:Account=Depends(require_operation("notifications.markRead"))):
    n=await session.scalar(select(Notification).where(Notification.id==notification_id,Notification.account_id==actor.id))
    if not n: fail(404,"NOT_FOUND","Notification not found")
    n.read_at=n.read_at or datetime.now(timezone.utc); await session.commit()
    count=await session.scalar(select(func.count()).select_from(Notification).where(Notification.account_id==actor.id,Notification.read_at.is_(None)))
    return {"unread_count":count or 0}

@router.get("/discipline/me",operation_id="discipline.mine")
async def discipline_mine(session:AsyncSession=Depends(get_db_session),actor:Account=Depends(require_operation("discipline.mine"))):
    return await _discipline(session,actor.id)

@router.get("/admin/students/{student_id}/discipline",operation_id="discipline.list")
async def discipline_list(student_id:UUID,session:AsyncSession=Depends(get_db_session),actor:Account=Depends(require_operation("discipline.list"))):
    await _account(session,student_id); return await _discipline(session,student_id)

@router.post("/admin/students/{student_id}/discipline",status_code=201,operation_id="discipline.create",dependencies=[Depends(require_same_origin)])
async def discipline_create(student_id:UUID,body:DisciplineCreate,session:AsyncSession=Depends(get_db_session),actor:Account=Depends(require_operation("discipline.create"))):
    student=await _account(session,student_id)
    if student.role not in {"student","employee"}: fail(404,"STUDENT_NOT_FOUND","Student not found")
    if body.ends_on and body.ends_on<date.today(): fail(422,"VALIDATION_ERROR","End date is in the past")
    record=DisciplineRecord(student_id=student_id,action=body.action,reason=body.reason,ends_on=body.ends_on,created_by=actor.id)
    session.add(record); await session.flush()
    await write_audit(session,actor_id=actor.id,action="discipline_created",area="discipline",target=str(record.id),detail=body.action)
    await _notify(session,student_id,"discipline","تحديث على حالة الاشتراك","تم تسجيل إجراء انضباطي على حسابك","home",None)
    await session.commit(); return await _discipline(session,student_id)

@router.post("/admin/discipline/{record_id}/lift",operation_id="discipline.lift",dependencies=[Depends(require_same_origin)])
async def discipline_lift(record_id:UUID,body:DisciplineLift,session:AsyncSession=Depends(get_db_session),actor:Account=Depends(require_operation("discipline.lift"))):
    row=await session.get(DisciplineRecord,record_id)
    if not row: fail(404,"NOT_FOUND","Discipline record not found")
    if row.lifted_at: fail(409,"ALREADY_LIFTED","Record already lifted")
    row.lifted_at=datetime.now(timezone.utc); row.lifted_by=actor.id; row.lift_note=body.note
    await write_audit(session,actor_id=actor.id,action="discipline_lifted",area="discipline",target=str(row.id),detail=body.note)
    await session.commit(); return await _discipline(session,row.student_id)

@router.post("/admin/events/{event_id}/registration",operation_id="events.openRegistration",dependencies=[Depends(require_same_origin)])
async def open_event_registration(event_id:UUID,body:EventRegistrationOpen,session:AsyncSession=Depends(get_db_session),actor:Account=Depends(require_operation("events.openRegistration")),key:str=Header(alias="Idempotency-Key",min_length=1)):
    event=await session.scalar(select(BusEventRequest).where(BusEventRequest.id==event_id).with_for_update())
    if not event: fail(404,"EVENT_NOT_FOUND","Event not found")
    now=datetime.now(timezone.utc)
    if body.closes_at<=now or body.closes_at >= _event_starts_at_utc(event):
        fail(422,"REGISTRATION_CLOSE_INVALID","Registration must close before the event starts")
    win=await session.scalar(select(EventRegistrationWindow).where(EventRegistrationWindow.event_id==event_id).with_for_update())
    if win and win.is_open and win.closes_at>now:
        fail(409,"REGISTRATION_ALREADY_OPEN","Registration is already open")
    if win: win.opens_at=now;win.closes_at=body.closes_at;win.places=body.places;win.is_open=True;win.closed_reason=None
    else: session.add(EventRegistrationWindow(event_id=event_id,opens_at=now,closes_at=body.closes_at,places=body.places,is_open=True))
    # Every student with a seat this term hears that registration opened (the events page promises it).
    riders = (await session.scalars(select(Subscription.user_id).join(Account, Account.id == Subscription.user_id).where(
        Subscription.status == "active", Account.role == "student", Account.is_active.is_(True)).distinct())).all()
    closes = body.closes_at.astimezone(ZoneInfo("Africa/Cairo")).strftime("%d/%m/%Y %H:%M")
    for student_id in riders:
        await _notify(session, student_id, "event_registration", "فُتح التسجيل في فعالية",
                      f"فتح مكتب النقل التسجيل لحافلات «{event.title}». يُغلق التسجيل {closes}.", "events")
    await session.commit(); return await event_registration_view(session,event_id,actor)

def _hhmm(value: time | None) -> str | None:
    return value.strftime("%H:%M") if value else None

SEATS_BY_BUS = {BusType.minibus: 14, BusType.coaster: 21, BusType.midibus: 33, BusType.large_bus: 50}

def _event_on(event: BusEventRequest) -> bool:
    """Only a request still on (waiting for Abu El Hol or confirmed) takes students."""
    return event.status in {EventRequestStatus.waiting_company, EventRequestStatus.confirmed}

def _registration_status(event: BusEventRequest, win: EventRegistrationWindow, count: int, now: datetime) -> str:
    if not _event_on(event) or not win.is_open or now >= win.closes_at or now >= _event_starts_at_utc(event):
        return "closed"
    return "full" if count >= win.places else "open"

async def event_registration_view(session:AsyncSession,event_id:UUID,actor:Account|None=None,lang:str="ar"):
    """The office's view of an event's student registration (contract: events.getRegistration)."""
    event=await session.get(BusEventRequest,event_id)
    if not event: fail(404,"EVENT_NOT_FOUND","Event not found")
    win=await session.scalar(select(EventRegistrationWindow).where(EventRegistrationWindow.event_id==event_id))
    now=datetime.now(timezone.utc)
    rows=list((await session.execute(select(EventStudentRegistration,Account).join(
        Account,Account.id==EventStudentRegistration.student_id).where(
        EventStudentRegistration.event_id==event_id).order_by(EventStudentRegistration.created_at))).all())
    arabic=lang.lower().startswith("ar")
    registration=None
    if win:
        registration={"status":_registration_status(event,win,len(rows),now),"closes_at":win.closes_at,
            "places":win.places,"registered_count":len(rows)}
    return {
        "registration":registration,
        "places_max":max(1,event.seats_requested or event.buses_requested*SEATS_BY_BUS.get(event.bus_type,21)),
        "can_open":win is None and _event_on(event) and event.event_date>=cairo_today() and now<_event_starts_at_utc(event),
        "can_manage":actor is None or actor.role=="transport_admin",
        "items":[{"student_id":str(a.id),"name":(a.name_ar if arabic and a.name_ar else a.name),"identifier":a.identifier,
            "faculty":(getattr(a,"faculty_ar",None) if arabic and getattr(a,"faculty_ar",None) else a.faculty),
            "level":a.level,"phone":r.phone or a.phone or "","note":r.note,"registered_at":r.created_at} for r,a in rows],
    }

@router.get("/admin/events/{event_id}/registration",operation_id="events.getRegistration")
async def get_event_registration(event_id:UUID,session:AsyncSession=Depends(get_db_session),actor:Account=Depends(require_operation("events.getRegistration")),lang:str=Header(default="ar",alias="Accept-Language")):
    return await event_registration_view(session,event_id,actor,lang)

@router.post("/admin/events/{event_id}/registration/close",operation_id="events.closeRegistration",dependencies=[Depends(require_same_origin)])
async def close_event_registration(event_id:UUID,session:AsyncSession=Depends(get_db_session),actor:Account=Depends(require_operation("events.closeRegistration")),key:str=Header(alias="Idempotency-Key",min_length=1)):
    win=await session.scalar(select(EventRegistrationWindow).where(EventRegistrationWindow.event_id==event_id))
    if not win: fail(404,"REGISTRATION_NOT_FOUND","Registration is not open")
    event=await session.get(BusEventRequest,event_id)
    if event and datetime.now(timezone.utc)>=_event_starts_at_utc(event): fail(409,"EVENT_ALREADY_STARTED","Registration must close before the event starts")
    win.is_open=False;win.closed_reason="closed_by_office";await session.commit()
    return await event_registration_view(session,event_id,actor)

@router.get("/student/events",operation_id="events.listForStudent")
async def list_student_events(session:AsyncSession=Depends(get_db_session),actor:Account=Depends(require_operation("events.listForStudent"))):
    now=datetime.now(timezone.utc)
    rows=list((await session.execute(select(BusEventRequest,EventRegistrationWindow).join(
        EventRegistrationWindow,EventRegistrationWindow.event_id==BusEventRequest.id).where(
        EventRegistrationWindow.is_open.is_(True),EventRegistrationWindow.closes_at>now,
        BusEventRequest.event_date>=date.today()).order_by(BusEventRequest.event_date))).all())
    return {"items":[await _student_event(session,event,win,actor.id,now) for event,win in rows]}

async def _student_event(session:AsyncSession,event:BusEventRequest,win:EventRegistrationWindow,student_id:UUID,now:datetime):
    """One event as the student's events page shows it (contract: studentEvent)."""
    count=await session.scalar(select(func.count()).select_from(EventStudentRegistration).where(EventStudentRegistration.event_id==event.id)) or 0
    registration=await session.scalar(select(EventStudentRegistration).where(
        EventStudentRegistration.event_id==event.id,EventStudentRegistration.student_id==student_id))
    return {"event_id":str(event.id),"title":event.title,"kind":event.kind,"event_date":event.event_date,
        "departs_at":_hhmm(event.departs_at),"returns_at":_hhmm(event.returns_at),"pickup":event.pickup,"destination":event.destination,
        "registration":{"status":_registration_status(event,win,count,now),"closes_at":win.closes_at,
            "places":win.places,"registered_count":count},
        "my_registration":{"registered_at":registration.created_at,"phone":registration.phone or ""} if registration else None}

@router.post("/student/events/{event_id}/registration",status_code=201,operation_id="events.register",dependencies=[Depends(require_same_origin)])
async def register_student_event(event_id:UUID,body:EventStudentRegister,session:AsyncSession=Depends(get_db_session),actor:Account=Depends(require_operation("events.register")),key:str=Header(alias="Idempotency-Key",min_length=1)):
    now=datetime.now(timezone.utc)
    event=await session.get(BusEventRequest,event_id)
    if not event: fail(404,"EVENT_NOT_FOUND","Event not found")
    if now >= _event_starts_at_utc(event): fail(409,"EVENT_ALREADY_STARTED","Event has already started")
    win=await session.scalar(select(EventRegistrationWindow).where(EventRegistrationWindow.event_id==event_id).with_for_update())
    if not win or not win.is_open or win.closes_at<=now: fail(409,"REGISTRATION_CLOSED","Registration is closed")
    count=await session.scalar(select(func.count()).select_from(EventStudentRegistration).where(EventStudentRegistration.event_id==event_id))
    if count >= win.places: fail(409,"EVENT_FULL","No places remain")
    if await session.scalar(select(EventStudentRegistration.id).where(EventStudentRegistration.event_id==event_id,EventStudentRegistration.student_id==actor.id)): fail(409,"ALREADY_REGISTERED","Already registered")
    session.add(EventStudentRegistration(event_id=event_id,student_id=actor.id,phone=body.phone,note=body.note))
    await session.commit();return await _student_event(session,event,win,actor.id,datetime.now(timezone.utc))

@router.delete("/student/events/{event_id}/registration",operation_id="events.unregister",dependencies=[Depends(require_same_origin)])
async def unregister_student_event(event_id:UUID,session:AsyncSession=Depends(get_db_session),actor:Account=Depends(require_operation("events.unregister")),key:str=Header(alias="Idempotency-Key",min_length=1)):
    event=await session.get(BusEventRequest,event_id)
    if not event: fail(404,"EVENT_NOT_FOUND","Event not found")
    if datetime.now(timezone.utc)>=_event_starts_at_utc(event): fail(409,"EVENT_ALREADY_STARTED","Event has already started")
    win=await session.scalar(select(EventRegistrationWindow).where(EventRegistrationWindow.event_id==event_id))
    if not win: fail(409,"NOT_REGISTERED","Registration not found")
    row=await session.scalar(select(EventStudentRegistration).where(EventStudentRegistration.event_id==event_id,EventStudentRegistration.student_id==actor.id))
    if not row: fail(409,"NOT_REGISTERED","Not registered")
    if win.closes_at<=datetime.now(timezone.utc): fail(409,"REGISTRATION_CLOSED","Event is closed")
    await session.delete(row);await session.commit();return await _student_event(session,event,win,actor.id,datetime.now(timezone.utc))

async def _forward_out(session:AsyncSession,row:ComplaintForward,lang:str):
    """One forwarded complaint as HSE / Registration see it (contract: forwardedComplaint)."""
    from sqlalchemy.orm import selectinload
    from app.modules.subscriptions.router import request_out, user_basic
    req=await session.scalar(select(Request).options(selectinload(Request.events),selectinload(Request.attachments)).where(Request.id==row.request_id))
    stu=await user_basic(session,req.student_id)
    by=await session.get(Account,row.forwarded_by)
    replier=await session.get(Account,row.replied_by) if row.replied_by else None
    return {"forward_id":str(row.id),"to":row.target_role,"request":await request_out(session,req,lang),
        "student":{"name":stu["name"],"identifier":stu["identifier"],"phone":stu["phone"] or "","faculty":stu["faculty"],"level":stu["level"]},
        "office_note":row.note,"forwarded_by":person_name(by.name, getattr(by, "name_ar", None)) if by else "","forwarded_at":row.created_at,
        "reply":{"note":row.reply,"by_name":person_name(replier.name, getattr(replier, "name_ar", None)) if replier else "","at":row.replied_at} if row.replied_at else None}

@router.get("/admin/forwarded-complaints",operation_id="requestDesk.listForwarded")
async def forwarded_list(session:AsyncSession=Depends(get_db_session),actor:Account=Depends(require_operation("requestDesk.listForwarded")),
                         lang:str=Header(default="ar",alias="Accept-Language")):
    query=select(ComplaintForward)
    if actor.role != "super_admin": query=query.where(ComplaintForward.target_role==actor.role)
    rows=list((await session.scalars(query)).all())
    waiting=sorted([r for r in rows if r.replied_at is None],key=lambda r:r.created_at)
    replied=sorted([r for r in rows if r.replied_at is not None],key=lambda r:r.replied_at,reverse=True)
    return {"items":[await _forward_out(session,r,lang) for r in waiting+replied]}

@router.get("/admin/forwarded-complaints/{forward_id}",operation_id="requestDesk.getForwarded")
async def forwarded_get(forward_id:UUID,session:AsyncSession=Depends(get_db_session),actor:Account=Depends(require_operation("requestDesk.getForwarded")),
                        lang:str=Header(default="ar",alias="Accept-Language")):
    row=await session.get(ComplaintForward,forward_id)
    if not row or actor.role not in {row.target_role,"transport_admin","super_admin"}: fail(404,"NOT_FOUND","Forward not found")
    return await _forward_out(session,row,lang)

@router.post("/admin/forwarded-complaints/{forward_id}/reply",operation_id="requestDesk.replyForwarded",dependencies=[Depends(require_same_origin)])
async def forwarded_reply(forward_id:UUID,body:ForwardReply,session:AsyncSession=Depends(get_db_session),actor:Account=Depends(require_operation("requestDesk.replyForwarded")),
                          lang:str=Header(default="ar",alias="Accept-Language")):
    row=await session.get(ComplaintForward,forward_id)
    if not row or actor.role!=row.target_role: fail(404,"NOT_FOUND","Forward not found")
    if row.replied_at: fail(409,"ALREADY_REPLIED","This forward already has a reply")
    row.reply=body.note;row.replied_by=actor.id;row.replied_at=datetime.now(timezone.utc);await session.commit()
    return await _forward_out(session,row,lang)

def ok_admin(_:None): return None
