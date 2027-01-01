"""RiderStatusProvider on Shafiq's Postgres draft (subscriptions, lines, stops, trips, trip_riders).

Agreement :566 says the watchlist status is the MORNING trip, so the trip used is the outbound trip of the
student's line on that day. Mapping of the draft's rider_state (labelled: the labels come from the contract
list, the mapping from the draft's own columns):
  no live subscription that day        -> no_subscription      (reports.schema_map.subscription_on_day_sql)
  live subscription, no outbound trip  -> no_service
  waiting / not_going / absent         -> the same word
  boarded, arrived_at empty            -> on_bus
  boarded, arrived_at set              -> arrived              (draft column arrived_at; no other source)
  checked_out                          -> checked_out
Things that stop this from guessing:
  - a live subscription on a day with an outbound trip but NO trip_riders row for the student raises 409
    RIDER_ROW_MISSING (the draft says that row is the roster, so a missing row is a data fault, not "waiting");
  - a line with two buses has two outbound trips; the row that holds the student is used; two rows for one student
    raise 409 RIDER_ROW_AMBIGUOUS;
  - the draft has no `suspended` rider state, so a suspended student shows as their stored state. The 16 Nov
    agreement update asks for `suspended` (:711), which the contract's WatchStatus list does not contain yet.
Student identity: subscriptions.student_id and trip_riders.student_id are matched to the watchlist's Account.id
(the same unconfirmed identity assumption as reports.schema_map).
"""
from __future__ import annotations

import uuid
from datetime import date

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.reports.schema_map import subscription_on_day_sql
from app.modules.stats.service import RiderStatus

_SQL = text(f"""
    SELECT DISTINCT ON (sub.student_id, tr.id)
        sub.student_id AS student_id,
        l.code AS line,
        l.id AS line_id,
        l.ar_name AS line_name,
        st.ar_name AS stop_name,
        st.pickup_time AS pickup_time,
        t.id AS trip_id,
        tr.id AS rider_id,
        tr.state::text AS state,
        tr.boarded_at AS boarded_at,
        tr.arrived_at AS arrived_at,
        tr.checked_out_at AS checked_out_at,
        tr.checkout_reason::text AS checkout_reason
    FROM subscriptions sub
    JOIN lines l ON l.id = sub.line_id
    LEFT JOIN trips t
        ON t.line_id = sub.line_id AND t.service_date = :day AND t.direction = 'outbound'
    LEFT JOIN trip_riders tr ON tr.trip_id = t.id AND tr.student_id = sub.student_id
    LEFT JOIN stops st ON st.id = COALESCE(tr.stop_id, sub.stop_id)
    WHERE sub.student_id = ANY(:ids)
      AND {subscription_on_day_sql('sub', 'CAST(:day AS date)')}
    ORDER BY sub.student_id, tr.id, sub.activated_at DESC
""")


def _fault(code: str, student: uuid.UUID) -> HTTPException:
    return HTTPException(status_code=409, detail={"code": code, "message": f"Trip data for student {student} is inconsistent."})


class DraftRiderStatusProvider:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def statuses(self, student_ids: list[uuid.UUID], service_date: date) -> dict[uuid.UUID, RiderStatus]:
        if not student_ids:
            return {}
        rows = (await self.session.execute(_SQL, {"ids": list(student_ids), "day": service_date})).mappings().all()
        by_student: dict[uuid.UUID, list] = {}
        for r in rows:
            by_student.setdefault(r["student_id"], []).append(r)
        out: dict[uuid.UUID, RiderStatus] = {}
        for sid, rs in by_student.items():
            with_trip = [r for r in rs if r["trip_id"] is not None]
            if not with_trip:
                out[sid] = RiderStatus(status="no_service", line=rs[0]["line"], line_id=rs[0]["line_id"], line_name=rs[0]["line_name"])
                continue
            held = [r for r in with_trip if r["rider_id"] is not None]
            if not held:
                raise _fault("RIDER_ROW_MISSING", sid)
            if len(held) > 1:
                raise _fault("RIDER_ROW_AMBIGUOUS", sid)
            r = held[0]
            state = r["state"]
            if state == "boarded":
                status = "arrived" if r["arrived_at"] is not None else "on_bus"
            elif state in ("waiting", "not_going", "absent", "checked_out"):
                status = state
            else:  # a state the contract list does not have: refuse, do not map
                raise HTTPException(status_code=409, detail={"code": "RIDER_STATE_UNMAPPED", "message": f"State {state!r} has no watchlist status."})
            out[sid] = RiderStatus(
                status=status, line=r["line"], line_id=r["line_id"], line_name=r["line_name"], stop_name=r["stop_name"], pickup_time=r["pickup_time"],
                boarded_at=r["boarded_at"], checked_out_at=r["checked_out_at"], checkout_reason=r["checkout_reason"],
            )
        return out
