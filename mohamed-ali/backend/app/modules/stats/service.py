from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Protocol
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.auth.models import Account
from app.modules.stats.models import WATCHLIST_LIMIT, SgWatchEntry
from app.modules.stats.schemas import WatchedStudent, WatchLine, WatchItem, WatchlistResponse

CAIRO = ZoneInfo("Africa/Cairo")
MAX_DAYS_BACK = 31


def _err(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "message": message})


@dataclass(frozen=True)
class RiderStatus:
    """What the trips owner reports for one student on one day. All fields come from their data."""

    status: str
    line: str | None = None
    line_id: uuid.UUID | None = None
    line_name: str | None = None
    stop_name: str | None = None
    pickup_time: time | None = None
    boarded_at: datetime | None = None
    checked_out_at: datetime | None = None
    checkout_reason: str | None = None


class RiderStatusProvider(Protocol):
    async def statuses(self, student_ids: list[uuid.UUID], service_date: date) -> dict[uuid.UUID, RiderStatus]:
        ...


def cairo_today() -> date:
    return datetime.now(CAIRO).date()


def validate_date(day: date | None) -> date:
    today = cairo_today()
    day = day or today
    if day > today or day < today - timedelta(days=MAX_DAYS_BACK):
        raise _err(422, "DATE_INVALID", "The date is in the future or more than 31 days back.")
    return day


class WatchlistService:
    def __init__(self, session: AsyncSession, provider: RiderStatusProvider) -> None:
        self.session = session
        self.provider = provider

    async def list(self, follower_id: uuid.UUID, day: date | None = None) -> WatchlistResponse:
        day = validate_date(day)
        rows = (
            await self.session.execute(
                select(SgWatchEntry, Account)
                .join(Account, Account.id == SgWatchEntry.student_id)
                .where(SgWatchEntry.follower_id == follower_id)
                .order_by(SgWatchEntry.created_at.asc(), SgWatchEntry.id.asc())
            )
        ).all()
        found = await self.provider.statuses([acc.id for _, acc in rows], day) if rows else {}
        items = []
        for entry, acc in rows:
            rs = found.get(acc.id) or RiderStatus(status="no_subscription")
            items.append(
                WatchItem(
                    student=WatchedStudent(
                        student_id=acc.id, identifier=acc.identifier, name=acc.name,
                        line=WatchLine(line_id=rs.line_id, code=rs.line, name=rs.line_name or rs.line)
                        if rs.line and rs.line_id else None,
                        stop_name=rs.stop_name,
                        pickup_time=rs.pickup_time.strftime("%H:%M") if rs.pickup_time else None,
                    ),
                    status=rs.status,  # type: ignore[arg-type]
                    boarded_at=rs.boarded_at, checked_out_at=rs.checked_out_at,
                    checkout_reason=rs.checkout_reason, added_at=entry.created_at,
                )
            )
        return WatchlistResponse(items=items, date=day, max=WATCHLIST_LIMIT)

    async def add(self, follower_id: uuid.UUID, identifier: str, day: date | None = None) -> WatchlistResponse:
        key = identifier.strip().casefold()
        student = (
            await self.session.execute(
                select(Account).where(Account.identifier_key == key, Account.role == "student")
            )
        ).scalar_one_or_none()
        if student is None:
            raise _err(404, "STUDENT_NOT_FOUND", "No student has this university ID.")
        # One lock per follower so two requests cannot both pass the count check.
        await self.session.execute(select(Account.id).where(Account.id == follower_id).with_for_update())
        already = (
            await self.session.execute(
                select(SgWatchEntry.id).where(
                    SgWatchEntry.follower_id == follower_id, SgWatchEntry.student_id == student.id
                )
            )
        ).first()
        if already:
            raise _err(409, "ALREADY_WATCHED", "This student is already on the list.")
        count = (
            await self.session.execute(
                select(func.count()).select_from(SgWatchEntry).where(SgWatchEntry.follower_id == follower_id)
            )
        ).scalar_one()
        if count >= WATCHLIST_LIMIT:
            raise _err(409, "WATCHLIST_FULL", f"The list holds at most {WATCHLIST_LIMIT} students.")
        try:
            async with self.session.begin_nested():
                self.session.add(SgWatchEntry(follower_id=follower_id, student_id=student.id))
                await self.session.flush()
        except IntegrityError:
            raise _err(409, "ALREADY_WATCHED", "This student is already on the list.") from None
        await self.session.commit()
        return await self.list(follower_id, day)

    async def remove(self, follower_id: uuid.UUID, student_id: uuid.UUID, day: date | None = None) -> WatchlistResponse:
        exists = (
            await self.session.execute(select(Account.id).where(Account.id == student_id, Account.role == "student"))
        ).first()
        if not exists:
            raise _err(404, "STUDENT_NOT_FOUND", "No student has this id.")
        entry = (
            await self.session.execute(
                select(SgWatchEntry).where(
                    SgWatchEntry.follower_id == follower_id, SgWatchEntry.student_id == student_id
                )
            )
        ).scalar_one_or_none()
        if entry is not None:  # not on the list: nothing to do, the answer is the current list
            await self.session.delete(entry)
            await self.session.commit()
        return await self.list(follower_id, day)
