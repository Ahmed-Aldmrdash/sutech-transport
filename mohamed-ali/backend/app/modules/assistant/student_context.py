"""student_context for the AI engine, built from the student's own rows on the draft tables.

Shape and limits come from assistant/HANDOFF.md (the AI team's consumer contract): keys name, subscription,
latest_payment, next_trip, open_requests; at most 2500 characters; no phone, national id or email. A missing key
means "no data" to the bot.

Sources (Shafiq's Postgres draft, names only, final merge may rename): subscriptions, terms, lines, stops,
payments, requests. The student is the shared account (schema_map identity assumption, unconfirmed).

next_trip is built from trips on the student's active subscription line: the first trip from today (Cairo) that has
not ended. Sent keys: service_date, direction, stop, time, status, bus.plate. NOT sent, no source in the drafts:
eta_minutes (no ETA) and campus_arrival (the line has an arrival window, not one time). status is the draft trip status
(not_started / in_progress); HANDOFF gives only the example "approaching", so that spelling is not produced.
time = the stop's pickup_time for an outbound trip, the trip's departure_time for a return trip (assumption).
Errors: only a missing draft table/column (Postgres 42P01/42703, i.e. a team table not merged yet) returns None,
logged with the SQLSTATE and the session is rolled back. Any other database error propagates; it is not hidden.
Status mapping: the draft enum says review_payment, HANDOFF says payment_review; the HANDOFF value is sent.
"""
from __future__ import annotations

import json
import logging
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.reports import schema_map as sm

log = logging.getLogger(__name__)
MAX_CHARS = 2500
_SUB_STATUS = {"review_payment": "payment_review"}
# kinds/statuses are the draft's own enums; "open" = not yet decided or closed
_MISSING_SCHEMA = ("42P01", "42703")  # undefined_table, undefined_column
_OPEN_REQUEST = ("guardian_awaiting", "submitted", "in_review")

_NAME = text(f"SELECT {sm.STUDENT_NAME} FROM {sm.STUDENT_TABLE} WHERE {sm.STUDENT_KEY} = :sid")
_SUB = text("""
    SELECT s.status::text AS status, l.ar_name AS line, st.ar_name AS stop, s.price_piasters
    FROM subscriptions s
    JOIN terms t ON t.id = s.term_id
    LEFT JOIN lines l ON l.id = s.line_id
    LEFT JOIN stops st ON st.id = s.stop_id
    WHERE s.student_id = :sid
    ORDER BY t.is_current DESC, t.starts_on DESC, s.created_at DESC LIMIT 1
""")
_PAY = text("""
    SELECT status::text AS status, rejection_reason FROM payments
    WHERE student_id = :sid ORDER BY created_at DESC LIMIT 1
""")
_NEXT = text("""
    SELECT t.service_date, t.direction::text AS direction, t.status::text AS status,
           st.ar_name AS stop, st.pickup_time, t.departure_time, b.plate_number
    FROM subscriptions s
    JOIN trips t ON t.line_id = s.line_id
    LEFT JOIN stops st ON st.id = s.stop_id
    LEFT JOIN buses b ON b.id = t.bus_id
    WHERE s.student_id = :sid AND s.status::text = 'active'
      AND t.service_date >= (now() AT TIME ZONE 'Africa/Cairo')::date AND t.status::text <> 'ended'
    ORDER BY t.service_date, t.departure_time LIMIT 1
""")
_REQ = text("""
    SELECT kind::text AS type, status::text AS status FROM requests
    WHERE student_id = :sid AND status::text = ANY(:open) ORDER BY created_at DESC LIMIT 10
""")


def _clip(ctx: dict) -> dict:
    """Drop the least important parts until the JSON fits the cap; never truncate inside a value."""
    for key in ("open_requests", "next_trip", "latest_payment", "subscription", "name"):
        if len(json.dumps(ctx, ensure_ascii=False)) <= MAX_CHARS:
            break
        ctx.pop(key, None)
    return ctx


async def build_student_context(session: AsyncSession, student_id: UUID) -> dict | None:
    """Return the context, or None when a draft table/column is not merged yet (the bot then sees "no data")."""
    try:
        sid = {"sid": student_id}
        ctx: dict = {}
        name = (await session.execute(_NAME, sid)).scalar_one_or_none()
        if name:
            ctx["name"] = name
        sub = (await session.execute(_SUB, sid)).mappings().first()
        if sub:
            ctx["subscription"] = {
                "status": _SUB_STATUS.get(sub["status"], sub["status"]),
                "line": sub["line"],
                "stop": sub["stop"],
                "price_egp": (sub["price_piasters"] // 100) if sub["price_piasters"] % 100 == 0
                else sub["price_piasters"] / 100,
            }
        pay = (await session.execute(_PAY, sid)).mappings().first()
        if pay:
            ctx["latest_payment"] = {"status": pay["status"], "rejection_reason": pay["rejection_reason"]}
        nt = (await session.execute(_NEXT, sid)).mappings().first()
        if nt:
            hhmm = lambda v: v.strftime("%H:%M") if v else None  # noqa: E731
            at = nt["pickup_time"] if nt["direction"] == "outbound" else nt["departure_time"]
            ctx["next_trip"] = {k: v for k, v in {
                "service_date": nt["service_date"].isoformat(), "direction": nt["direction"], "stop": nt["stop"],
                "time": hhmm(at), "status": nt["status"],
                "bus": {"plate": nt["plate_number"]} if nt["plate_number"] else None,
            }.items() if v is not None}
        reqs = (await session.execute(_REQ, {**sid, "open": list(_OPEN_REQUEST)})).mappings().all()
        if reqs:
            ctx["open_requests"] = [{"type": r["type"], "status": r["status"]} for r in reqs]
        return _clip(ctx) or None
    except DBAPIError as exc:
        code = getattr(exc.orig, "sqlstate", None) or getattr(exc.orig, "pgcode", None)
        if code not in _MISSING_SCHEMA:
            raise
        log.warning("student_context unavailable: draft table/column missing (SQLSTATE %s)", code, exc_info=True)
        await session.rollback()
        return None
