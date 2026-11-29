"""Overview service. Reads everything through an OverviewProvider The default is draft_overview.DraftOverviewProvider (lines/trips built, SOS/events/violations/queues answer
503 OVERVIEW_SOURCE_MISSING). There is no zero-filled fallback on purpose.

Derived here, from the provider's own rows (labelled assumptions, see OVERVIEW_ASSUMPTIONS):
  totals.lines            = number of lines returned
  totals.lines_running    = lines whose status is in_progress
  totals.lines_delayed    = lines whose delay_minutes is not null
  totals.subscribers/rode/not_going/absent = sums over lines
Date rule (agreement 367edcd :577): today in Cairo when omitted; a future day or more than 31 days back is
DATE_INVALID (422).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Protocol
from zoneinfo import ZoneInfo

from fastapi import HTTPException

from app.modules.stats.overview_schemas import (
    OfficeQueues,
    OpsOverviewResponse,
    OverviewEmergency,
    OverviewEvent,
    OverviewLine,
    OverviewTotals,
    SgOverviewResponse,
)

CAIRO = ZoneInfo("Africa/Cairo")
MAX_DAYS_BACK = 31

OVERVIEW_ASSUMPTIONS = (
    # Source: frontend sg-office/mock.ts overviewOf (367edcd), the only definition; the agreement is silent.
    "totals are sums of the per-line values",
    "lines_running = lines with status in_progress",
    "lines_delayed = lines with delay_minutes not null",
    "rode = boarded + checked_out (sg-office toSgLine); subscribers = all riders, 0 on a no_service line",
)


@dataclass(frozen=True)
class DayInfo:
    is_service_day: bool
    previous_service_day: date | None  # only meaningful on a day with no buses


class OverviewProvider(Protocol):
    async def day_info(self, day: date) -> DayInfo: ...
    async def lines(self, day: date) -> list[OverviewLine]: ...
    async def emergencies(self, day: date) -> list[OverviewEmergency]: ...
    async def events(self, day: date) -> list[OverviewEvent]: ...
    async def violations_new(self, day: date) -> int: ...
    async def queues(self) -> OfficeQueues: ...  # what waits now, whatever the day (ops overview only)


def _date_invalid() -> HTTPException:
    return HTTPException(
        status_code=422,
        detail={"code": "DATE_INVALID", "message": "التاريخ لازم يكون النهارده أو لحد 31 يوم قبله."},
    )


class OverviewService:
    def __init__(self, provider: OverviewProvider, now: datetime | None = None) -> None:
        self.provider = provider
        self._now = now

    def _today(self) -> tuple[date, datetime]:
        now = self._now or datetime.now(CAIRO)
        return now.astimezone(CAIRO).date(), now

    def resolve_day(self, day: date | None) -> tuple[date, datetime]:
        today, now = self._today()
        chosen = day or today
        if chosen > today or chosen < today - timedelta(days=MAX_DAYS_BACK):
            raise _date_invalid()
        return chosen, now

    async def _base(self, day: date | None) -> dict:
        chosen, now = self.resolve_day(day)
        info = await self.provider.day_info(chosen)
        lines = await self.provider.lines(chosen)
        totals = OverviewTotals(
            lines=len(lines),
            lines_running=sum(1 for x in lines if x.status == "in_progress"),
            lines_delayed=sum(1 for x in lines if x.delay_minutes is not None),
            subscribers=sum(x.subscribers for x in lines),
            rode=sum(x.rode for x in lines),
            not_going=sum(x.not_going for x in lines),
            absent=sum(x.absent for x in lines),
        )
        return dict(
            date=chosen,
            is_today=chosen == self._today()[0],
            is_service_day=info.is_service_day,
            previous_service_day=info.previous_service_day if not info.is_service_day else None,
            generated_at=now,
            totals=totals,
            lines=lines,
            emergencies=await self.provider.emergencies(chosen),
            events=await self.provider.events(chosen),
            violations_new=await self.provider.violations_new(chosen),
        )

    async def sg_overview(self, day: date | None) -> SgOverviewResponse:
        return SgOverviewResponse(**await self._base(day))

    async def ops_overview(self, day: date | None) -> OpsOverviewResponse:
        base = await self._base(day)
        return OpsOverviewResponse(**base, queues=await self.provider.queues())
