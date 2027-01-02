"""Secretary General and operations overview endpoints.
Default provider: draft_overview.DraftOverviewProvider."""
from __future__ import annotations

from app.common.i18n import place_name

from datetime import date, datetime, time, timedelta, timezone
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.operations.models import Bus, BusEventRequest, EventRequestStatus, Line, BusLivePosition, Trip, TripStatus
from app.modules.sos.models import SOSReport
from app.modules.subscriptions.router import Request, RequestKind, RequestStatus, Violation
from app.db.session import get_db_session
from app.modules.stats.draft_overview import DraftOverviewProvider

from app.modules.auth.dependencies import require_operation
from app.modules.auth.models import Account
from app.modules.stats.overview_schemas import (
    BusInfo, LineRef, OfficeQueues, OpsOverviewResponse, OverviewEmergency,
    OverviewEvent, SgOverviewResponse,
)
from app.modules.stats.overview_service import OverviewProvider, OverviewService

router = APIRouter(tags=["Stats"])

sg_guard = require_operation("sg.overview")
ops_guard = require_operation("ops.overview")


def get_overview_provider(session: AsyncSession = Depends(get_db_session)) -> OverviewProvider:
    """Compose the existing shared tables into the overview contract."""
    if session is None:
        return DraftOverviewProvider(None)

    async def line_ref(value: str) -> LineRef | None:
        try:
            line = await session.get(Line, UUID(value))
        except ValueError:
            return None
        return LineRef(line_id=str(line.id), code=line.code, name=place_name(line.ar_name, line.en_name)) if line else None

    async def emergencies(day: date) -> list[OverviewEmergency]:
        rows = (await session.scalars(
            select(SOSReport).where(func.date(SOSReport.created_at) == day)
            .order_by(SOSReport.created_at.desc())
        )).all()
        result = []
        for row in rows:
            line = await line_ref(row.line_id)
            if line and row.type in {"medical", "breakdown", "accident"} and row.status in {"open", "acknowledged", "closed"}:
                result.append(OverviewEmergency(
                    sos_id=str(row.id), type=row.type, status=row.status, line=line, raised_at=row.created_at
                ))
        return result

    async def events(day: date) -> list[OverviewEvent]:
        rows = (await session.scalars(
            select(BusEventRequest).where(BusEventRequest.event_date == day)
            .order_by(BusEventRequest.departs_at)
        )).all()
        return [OverviewEvent(
            event_id=str(row.id), reference=row.reference, kind=row.kind, title=row.title,
            status=row.status.value if hasattr(row.status, "value") else row.status,
            departs_at=datetime.combine(row.event_date, row.departs_at).replace(tzinfo=timezone.utc).isoformat(),
            destination=row.destination, students_count=row.students_count, buses=row.buses_requested,
        ) for row in rows if row.kind in {"military_education", "open_day", "competition", "field_trip", "sports", "other"}]

    async def violations_new(day: date) -> int:
        return int(await session.scalar(
            select(func.count(Violation.id)).where(func.date(Violation.created_at) == day)
        ) or 0)

    async def queues() -> OfficeQueues:
        open_sos = int(await session.scalar(
            select(func.count(SOSReport.id)).where(SOSReport.status == "open")
        ) or 0)
        pending = Request.status.in_([RequestStatus.submitted, RequestStatus.in_review])
        requests_new = int(await session.scalar(select(func.count(Request.id)).where(
            pending, Request.kind != RequestKind.complaint
        )) or 0)
        complaints_new = int(await session.scalar(select(func.count(Request.id)).where(
            pending, Request.kind == RequestKind.complaint
        )) or 0)
        events_waiting = int(await session.scalar(select(func.count(BusEventRequest.id)).where(
            BusEventRequest.status == EventRequestStatus.waiting_company
        )) or 0)
        gps_cutoff = datetime.now(timezone.utc) - timedelta(minutes=5)
        # Only buses out on a trip right now can be "offline": a parked bus sends nothing by design.
        gps_offline = int(await session.scalar(select(func.count(func.distinct(Trip.bus_id))).outerjoin(
            BusLivePosition, BusLivePosition.bus_id == Trip.bus_id
        ).where(Trip.status == TripStatus.in_progress, or_(
            BusLivePosition.bus_id.is_(None), BusLivePosition.recorded_at < gps_cutoff
        ))) or 0)
        return OfficeQueues(
            emergencies_open=open_sos, gps_offline=gps_offline, requests_new=requests_new,
            complaints_new=complaints_new, events_waiting=events_waiting,
        )

    return DraftOverviewProvider(
        session, emergencies=emergencies, events=events, violations_new=violations_new, queues=queues
    )


def get_overview_service(provider: OverviewProvider = Depends(get_overview_provider)) -> OverviewService:
    return OverviewService(provider)


@router.get("/admin/sg/overview", response_model=SgOverviewResponse, operation_id="sg.overview")
async def sg_overview(
    _: Annotated[Account, Depends(sg_guard)],
    service: Annotated[OverviewService, Depends(get_overview_service)],
    day: date | None = Query(default=None, alias="date"),
) -> SgOverviewResponse:
    return await service.sg_overview(day)


@router.get("/admin/overview", response_model=OpsOverviewResponse, operation_id="ops.overview")
async def ops_overview(
    _: Annotated[Account, Depends(ops_guard)],
    service: Annotated[OverviewService, Depends(get_overview_service)],
    day: date | None = Query(default=None, alias="date"),
) -> OpsOverviewResponse:
    return await service.ops_overview(day)
