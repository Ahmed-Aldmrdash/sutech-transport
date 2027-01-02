"""Endpoints for "bookings decide buses": term settings, a line's buses and their stop split,
the planning page, supervisors, and the term's bus request with Abu El Hol."""

import uuid

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db_session
from app.modules.auth.dependencies import require_roles, require_same_origin
from app.modules.auth.models import Account
from app.modules.operations import planning
from app.modules.operations.schemas import (
    AssignmentUpdateIn,
    BusPlanIn,
    FleetReplyIn,
    FleetRequestIn,
    FleetUnitIn,
    FleetUnitReviewIn,
    LineBusIn,
    StudentBusIn,
    SupervisorIn,
    TermSettingsIn,
    TermStartIn,
    StopLocationIn,
)
from app.modules.operations import terms

router = APIRouter()
csrf = Depends(require_same_origin)
office_view = require_roles("transport_admin", "super_admin")
transport_only = require_roles("transport_admin")  # the super admin only looks
fleet_view = require_roles("transport_admin", "super_admin", "bus_company")
fleet_sides = require_roles("transport_admin", "bus_company")
bus_company_only = require_roles("bus_company")


@router.get("/admin/term-settings")
async def get_term_settings(session: AsyncSession = Depends(get_db_session), user: Account = Depends(office_view)):
    return await planning.term_settings(session)


@router.put("/admin/term-settings", dependencies=[csrf])
async def put_term_settings(body: TermSettingsIn, session: AsyncSession = Depends(get_db_session),
                            user: Account = Depends(transport_only)):
    return await planning.update_term_settings(session, user, body.model_dump(exclude_unset=True))


@router.put("/admin/lines/{line_id}/stops/{stop_id}/location", dependencies=[csrf])
async def put_stop_location(line_id: uuid.UUID, stop_id: uuid.UUID, body: StopLocationIn,
                            session: AsyncSession = Depends(get_db_session), user: Account = Depends(transport_only)):
    from app.common.audit import write_audit
    from app.modules.operations.models import Stop
    from app.modules.operations.service import err

    stop = await session.get(Stop, stop_id)
    if not stop or stop.line_id != line_id:
        raise err(404, "STOP_NOT_FOUND")
    stop.lat, stop.lng = round(body.lat, 6), round(body.lng, 6)
    await write_audit(session, actor_id=user.id, action="stop_location_set", area="lines", target=str(line_id),
                      detail=f"{stop.ar_name}: {stop.lat}, {stop.lng}")
    await session.commit()
    return {"stop_id": str(stop.id), "location": {"lat": stop.lat, "lng": stop.lng}}


@router.get("/admin/terms")
async def get_terms(session: AsyncSession = Depends(get_db_session), user: Account = Depends(office_view)):
    return await terms.list_terms(session)


@router.post("/admin/terms", status_code=201, dependencies=[csrf])
async def post_term(body: TermStartIn, session: AsyncSession = Depends(get_db_session),
                    user: Account = Depends(transport_only)):
    return await terms.start_next_term(session, user, body.model_dump())


@router.get("/admin/lines/{line_id}/buses")
async def get_line_buses(line_id: uuid.UUID, session: AsyncSession = Depends(get_db_session),
                         user: Account = Depends(office_view)):
    return await planning.line_buses(session, line_id)


@router.post("/admin/lines/{line_id}/buses", status_code=201, dependencies=[csrf])
async def post_line_bus(line_id: uuid.UUID, body: LineBusIn, session: AsyncSession = Depends(get_db_session),
                        user: Account = Depends(transport_only)):
    return await planning.add_bus_to_line(session, user, line_id, body.model_dump(exclude_unset=True))


@router.patch("/admin/assignments/{assignment_id}", dependencies=[csrf])
async def patch_assignment(assignment_id: uuid.UUID, body: AssignmentUpdateIn,
                           session: AsyncSession = Depends(get_db_session), user: Account = Depends(transport_only)):
    return await planning.update_assignment(session, user, assignment_id, body.model_dump(exclude_unset=True))


@router.delete("/admin/assignments/{assignment_id}", dependencies=[csrf])
async def delete_assignment(assignment_id: uuid.UUID, session: AsyncSession = Depends(get_db_session),
                            user: Account = Depends(transport_only)):
    return await planning.remove_assignment(session, user, assignment_id)


@router.put("/admin/subscriptions/{subscription_id}/bus", dependencies=[csrf])
async def put_student_bus(subscription_id: uuid.UUID, body: StudentBusIn,
                          session: AsyncSession = Depends(get_db_session), user: Account = Depends(transport_only)):
    return await planning.place_student(session, user, subscription_id, body.assignment_id)


@router.get("/admin/planning")
async def get_planning(session: AsyncSession = Depends(get_db_session), user: Account = Depends(office_view)):
    return await planning.planning(session)


@router.put("/admin/lines/{line_id}/bus-plan", dependencies=[csrf])
async def put_bus_plan(line_id: uuid.UUID, body: BusPlanIn, session: AsyncSession = Depends(get_db_session),
                       user: Account = Depends(transport_only)):
    items = [i.model_dump(mode="json") for i in body.items] if body.items is not None else None
    return await planning.set_bus_plan(session, user, line_id, items)


@router.get("/admin/supervisors")
async def get_supervisors(session: AsyncSession = Depends(get_db_session), user: Account = Depends(office_view)):
    return await planning.supervisors(session)


@router.post("/admin/supervisors", status_code=201, dependencies=[csrf])
async def post_supervisor(body: SupervisorIn, session: AsyncSession = Depends(get_db_session),
                          user: Account = Depends(transport_only)):
    return await planning.create_supervisor(session, user, body.model_dump())


@router.get("/fleet-requests")
async def get_fleet_requests(session: AsyncSession = Depends(get_db_session), user: Account = Depends(fleet_view)):
    return await planning.fleet_requests(session, user)


@router.post("/fleet-requests", status_code=201, dependencies=[csrf])
async def post_fleet_request(body: FleetRequestIn, session: AsyncSession = Depends(get_db_session),
                             user: Account = Depends(transport_only)):
    return await planning.create_fleet_request(session, user, body.model_dump(mode="json"))


@router.get("/fleet-requests/{request_id}")
async def get_fleet_request(request_id: uuid.UUID, session: AsyncSession = Depends(get_db_session),
                            user: Account = Depends(fleet_view)):
    return await planning.fleet_request_detail(session, user, request_id)


@router.post("/fleet-requests/{request_id}/reply", dependencies=[csrf])
async def post_fleet_reply(request_id: uuid.UUID, body: FleetReplyIn, session: AsyncSession = Depends(get_db_session),
                           user: Account = Depends(fleet_sides)):
    return await planning.reply_fleet_request(session, user, request_id, body.model_dump(mode="json"))


@router.post("/fleet-requests/{request_id}/units", status_code=201, dependencies=[csrf])
async def post_fleet_unit(request_id: uuid.UUID, body: FleetUnitIn, session: AsyncSession = Depends(get_db_session),
                          user: Account = Depends(bus_company_only)):
    return await planning.submit_unit(session, user, request_id, body.model_dump(mode="python"))


@router.post("/fleet-units/{unit_id}/review", dependencies=[csrf])
async def post_fleet_unit_review(unit_id: uuid.UUID, body: FleetUnitReviewIn,
                                 session: AsyncSession = Depends(get_db_session), user: Account = Depends(transport_only)):
    return await planning.review_unit(session, user, unit_id, body.model_dump())
