"""OverviewProvider on Shafiq's Postgres draft: the lines/trips/riders/bus part is built, the rest names its gap.

BUILT (from lines, trips, trip_riders, buses, drivers, trip_replacements, trip_delays, line_assignments):
  one row per active line. The line's morning (outbound) trip decides the row, the same convention as the watchlist
  (agreement 566-568). status = trip.status, or no_service when the line has no outbound trip that day.
  subscribers/not_going/absent = trip_riders by state, rode = states chosen by ReportsPolicy.rode_states
  (503 POLICY_REQUIRED while unset, same field as the reports). A no_service line has zeros.
  bus = the trip's bus and driver (trips.driver_id, else the bus default driver). replaced = the trip has a
  trip_replacements row. delay_minutes = the latest trip_delays row, null when absent or not > 0.
  day_info: a service day is a day with at least one trip; previous_service_day = latest earlier day with a trip.
ASSUMED, labelled: trips.bus_id is the CURRENT bus after a replacement; the latest delay report is the current delay.
Named errors (409): OVERVIEW_TRIP_AMBIGUOUS (a line has 2 outbound trips that day, but the contract carries one
`bus` per line, so lines with two buses need a contract answer), OVERVIEW_LINE_BUS_AMBIGUOUS / OVERVIEW_LINE_BUS_MISSING
(no_service line with 2 / 0 active assignments), OVERVIEW_DRIVER_MISSING (no driver on trip or bus).

NOT BUILT, each raises 503 OVERVIEW_SOURCE_MISSING naming the source until an owner passes a callable:
  emergencies (SOS owner), events (events owner), violations_new (violations owner), queues (SOS/requests/events/GPS;
  gps_offline also needs a threshold nobody defined). The endpoint therefore returns 503, not a partial body.
"""
from __future__ import annotations

from datetime import date
from typing import Awaitable, Callable

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.reports import policy
from app.modules.stats.overview_schemas import (
    BusInfo,
    LineRef,
    OfficeQueues,
    OverviewEmergency,
    OverviewEvent,
    OverviewLine,
)
from app.modules.stats.overview_service import DayInfo


def _err(code: str, message: str, status: int = 409, **extra) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "message": message, **extra})


def _missing(source: str) -> HTTPException:
    return _err("OVERVIEW_SOURCE_MISSING", f"Overview source '{source}' is not provided by its owner yet.",
                status=503, source=source)


_TRIPS = text("""
    SELECT l.id AS line_id, l.code, l.ar_name,
           t.id AS trip_id, t.status::text AS status,
           b.plate_number, b.bus_type::text AS bus_type,
           COALESCE(dt.full_name, db.full_name) AS driver_name,
           EXISTS (SELECT 1 FROM trip_replacements r WHERE r.trip_id = t.id) AS replaced,
           (SELECT d.minutes FROM trip_delays d WHERE d.trip_id = t.id ORDER BY d.reported_at DESC LIMIT 1) AS delay
    FROM lines l
    LEFT JOIN trips t ON t.line_id = l.id AND t.service_date = :day AND t.direction = 'outbound'
    LEFT JOIN buses b ON b.id = t.bus_id
    LEFT JOIN drivers dt ON dt.id = t.driver_id
    LEFT JOIN drivers db ON db.id = b.default_driver_id
    WHERE l.is_active
    ORDER BY l.code, t.departure_time, t.id
""")


def _counts_sql(rode: str) -> str:
    return f"""
    SELECT trip_id,
           COUNT(*) AS subscribers,
           COUNT(*) FILTER (WHERE state::text IN ({rode})) AS rode,
           COUNT(*) FILTER (WHERE state::text = 'not_going') AS not_going,
           COUNT(*) FILTER (WHERE state::text = 'absent') AS absent
    FROM trip_riders WHERE trip_id = ANY(:ids) GROUP BY trip_id
"""


_ASSIGN = text("""
    SELECT la.line_id, b.plate_number, b.bus_type::text AS bus_type, COALESCE(d.full_name, db.full_name) AS driver_name
    FROM line_assignments la
    JOIN buses b ON b.id = la.bus_id
    LEFT JOIN drivers d ON d.id = la.driver_id
    LEFT JOIN drivers db ON db.id = b.default_driver_id
    WHERE la.is_active AND la.starts_on <= :day AND (la.ends_on IS NULL OR la.ends_on >= :day)
""")
_DAYINFO = text("""
    SELECT EXISTS (SELECT 1 FROM trips WHERE service_date = :day) AS served,
           (SELECT MAX(service_date) FROM trips WHERE service_date < :day) AS prev
""")


class DraftOverviewProvider:
    def __init__(
        self,
        session: AsyncSession,
        *,
        emergencies: Callable[[date], Awaitable[list[OverviewEmergency]]] | None = None,
        events: Callable[[date], Awaitable[list[OverviewEvent]]] | None = None,
        violations_new: Callable[[date], Awaitable[int]] | None = None,
        queues: Callable[[], Awaitable[OfficeQueues]] | None = None,
    ) -> None:
        self.session = session
        self._em, self._ev, self._vi, self._qu = emergencies, events, violations_new, queues

    async def day_info(self, day: date) -> DayInfo:
        row = (await self.session.execute(_DAYINFO, {"day": day})).mappings().one()
        return DayInfo(is_service_day=bool(row["served"]), previous_service_day=row["prev"])

    async def lines(self, day: date) -> list[OverviewLine]:
        rode = policy.rode_sql("overview")
        rows = (await self.session.execute(_TRIPS, {"day": day})).mappings().all()
        per_line: dict = {}
        for r in rows:
            per_line.setdefault(r["line_id"], []).append(r)
        trip_ids = [r["trip_id"] for r in rows if r["trip_id"] is not None]
        counts = {}
        if trip_ids:
            res = await self.session.execute(text(_counts_sql(rode)), {"ids": trip_ids})
            counts = {c["trip_id"]: c for c in res.mappings().all()}
        assign: dict = {}
        for a in (await self.session.execute(_ASSIGN, {"day": day})).mappings().all():
            assign.setdefault(a["line_id"], []).append(a)
        out: list[OverviewLine] = []
        for line_id, rs in per_line.items():
            first = rs[0]
            ref = LineRef(line_id=str(line_id), code=first["code"], name=first["ar_name"])
            trips = [r for r in rs if r["trip_id"] is not None]
            if len(trips) > 1:
                raise _err("OVERVIEW_TRIP_AMBIGUOUS",
                           f"Line {first['code']} has {len(trips)} outbound trips on {day}; the contract has one bus per line.")
            if trips:
                t = trips[0]
                plate, btype, driver = t["plate_number"], t["bus_type"], t["driver_name"]
                c = counts.get(t["trip_id"])
                nums = dict(subscribers=c["subscribers"], rode=c["rode"], not_going=c["not_going"],
                            absent=c["absent"]) if c else dict(subscribers=0, rode=0, not_going=0, absent=0)
                status, replaced = t["status"], bool(t["replaced"])
                delay = t["delay"] if t["delay"] and t["delay"] > 0 else None
            else:
                a = assign.get(line_id, [])
                if len(a) != 1:
                    code = "OVERVIEW_LINE_BUS_AMBIGUOUS" if a else "OVERVIEW_LINE_BUS_MISSING"
                    raise _err(code, f"Line {first['code']} has {len(a)} active bus assignments and no trip on {day}.")
                plate, btype, driver = a[0]["plate_number"], a[0]["bus_type"], a[0]["driver_name"]
                nums = dict(subscribers=0, rode=0, not_going=0, absent=0)
                status, replaced, delay = "no_service", False, None
            if not driver:
                raise _err("OVERVIEW_DRIVER_MISSING", f"Line {first['code']} has no driver on trip or bus.")
            out.append(OverviewLine(line=ref, bus=BusInfo(plate=plate, bus_type=btype, driver_name=driver),
                                    replaced=replaced, status=status, delay_minutes=delay, **nums))
        return out

    async def emergencies(self, day: date) -> list[OverviewEmergency]:
        if self._em is None:
            raise _missing("sos")
        return await self._em(day)

    async def events(self, day: date) -> list[OverviewEvent]:
        if self._ev is None:
            raise _missing("events")
        return await self._ev(day)

    async def violations_new(self, day: date) -> int:
        if self._vi is None:
            raise _missing("violations")
        return await self._vi(day)

    async def queues(self) -> OfficeQueues:
        if self._qu is None:
            raise _missing("office_queues")
        return await self._qu()
