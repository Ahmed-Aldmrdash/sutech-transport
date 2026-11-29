"""Watchlist routes. NOT mounted: Ali assembles the app. Rider status comes from DraftRiderStatusProvider
(Shafiq's Postgres draft names); override get_rider_status_provider if the final trip tables differ."""
from __future__ import annotations

from datetime import date
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db_session
from app.modules.auth.dependencies import require_operation, require_same_origin
from app.modules.auth.models import Account
from app.modules.stats.draft_rider_status import DraftRiderStatusProvider
from app.modules.stats.schemas import WatchAddRequest, WatchlistResponse
from app.modules.stats.service import RiderStatusProvider, WatchlistService

router = APIRouter(tags=["Stats"])


def get_rider_status_provider(session: AsyncSession = Depends(get_db_session)) -> RiderStatusProvider:
    """Default: the draft-schema provider. Override point if the final trip tables are named differently."""
    return DraftRiderStatusProvider(session)


def get_watchlist_service(
    session: AsyncSession = Depends(get_db_session),
    provider: RiderStatusProvider = Depends(get_rider_status_provider),
) -> WatchlistService:
    return WatchlistService(session, provider)


@router.get("/admin/sg/watchlist", response_model=WatchlistResponse)
async def list_watchlist(
    account: Annotated[Account, Depends(require_operation("sg.watchlist"))],
    service: Annotated[WatchlistService, Depends(get_watchlist_service)],
    day: date | None = Query(default=None, alias="date"),
) -> WatchlistResponse:
    return await service.list(account.id, day)


@router.post("/admin/sg/watchlist", response_model=WatchlistResponse)
async def watch_student(
    body: WatchAddRequest,
    _: Annotated[None, Depends(require_same_origin)],
    account: Annotated[Account, Depends(require_operation("sg.watch"))],
    service: Annotated[WatchlistService, Depends(get_watchlist_service)],
) -> WatchlistResponse:
    return await service.add(account.id, body.identifier)


@router.delete("/admin/sg/watchlist/{student_id}", response_model=WatchlistResponse)
async def unwatch_student(
    student_id: UUID,
    _: Annotated[None, Depends(require_same_origin)],
    account: Annotated[Account, Depends(require_operation("sg.unwatch"))],
    service: Annotated[WatchlistService, Depends(get_watchlist_service)],
) -> WatchlistResponse:
    return await service.remove(account.id, student_id)
