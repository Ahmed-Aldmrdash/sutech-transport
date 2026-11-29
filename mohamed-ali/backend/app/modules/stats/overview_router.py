"""GET /admin/sg/overview and GET /admin/overview. NOT mounted: Ali assembles the app.
Default provider: draft_overview.DraftOverviewProvider."""
from __future__ import annotations

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db_session
from app.modules.stats.draft_overview import DraftOverviewProvider

from app.modules.auth.dependencies import require_operation
from app.modules.auth.models import Account
from app.modules.stats.overview_schemas import OpsOverviewResponse, SgOverviewResponse
from app.modules.stats.overview_service import OverviewProvider, OverviewService

router = APIRouter(tags=["Stats"])

sg_guard = require_operation("sg.overview")
ops_guard = require_operation("ops.overview")


def get_overview_provider(session: AsyncSession = Depends(get_db_session)) -> OverviewProvider:
    """Default: lines/trips from the draft tables; SOS, events, violations, queues answer 503
    OVERVIEW_SOURCE_MISSING until their owners pass a source (see draft_overview.py). Override point."""
    return DraftOverviewProvider(session)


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
