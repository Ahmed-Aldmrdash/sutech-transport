"""Per-student request limiter for the assistant: sliding window, shared across workers.

State lives in Postgres (the only shared store in this repo). One row per ADMITTED request.

Semantics:
- Window: the last `window_seconds` (default 60) before now, measured with the database
  clock (clock_timestamp), so every worker agrees. Not a fixed minute bucket.
- Limit: at most `limit` (default 20) admitted requests per student in any such window.
- Admission is counted BEFORE the AI engine is called, so a request that later fails
  (engine down, bad reply) still counts. A request refused here is NOT recorded, so
  hammering while limited does not extend the block.
- Atomic across workers: a per-student advisory lock (transaction scoped) serializes
  count-then-insert for the same student. Different students do not block each other.
- The key is exactly the student_id the caller passes. No identity mapping is made here
  and the table has no foreign key, so the open users/auth_accounts decision does not matter.
- Requests that fail before reaching this function (401, 403, 422 validation) are not counted.
- `admit` opens its own session/transaction from a session factory (never the request session),
  commits on return, and rolls back and releases the lock on cancellation or error.

Wired as a route dependency (router.enforce_assistant_rate_limit). Requires table assistant_rate_events from Ali's migration (see proposal/).
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

DEFAULT_LIMIT = 20
DEFAULT_WINDOW_SECONDS = 60

# Prepared DDL for review. Not applied anywhere.
DDL = """
CREATE TABLE IF NOT EXISTS assistant_rate_events (
    id           BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    student_id   UUID NOT NULL,
    requested_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX IF NOT EXISTS ix_assistant_rate_events_student_time
    ON assistant_rate_events (student_id, requested_at);
"""


@dataclass(frozen=True)
class RateDecision:
    allowed: bool
    used: int  # admitted requests in the window, including this one when allowed
    limit: int
    retry_after_seconds: int  # 0 when allowed


async def admit(
    session_factory: async_sessionmaker[AsyncSession],
    student_id: UUID,
    *,
    limit: int = DEFAULT_LIMIT,
    window_seconds: float = DEFAULT_WINDOW_SECONDS,
) -> RateDecision:
    """Record one request for student_id if under the limit.

    Runs in its OWN session and transaction taken from `session_factory`, never the
    request's session, so it cannot commit or roll back the caller's pending work.
    The transaction commits on return (admission is durable even if the later AI call
    fails). If the task is cancelled or anything raises, the transaction rolls back and
    the advisory lock is released with it.
    """
    key = f"assistant_rate:{student_id}"
    async with session_factory() as session:
        async with session.begin():
            await session.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": key}
            )
            row = (
                await session.execute(
                    text(
                        """
                        SELECT count(*) AS n,
                               min(requested_at) AS oldest,
                               clock_timestamp() AS now_ts
                        FROM assistant_rate_events
                        WHERE student_id = :sid
                          AND requested_at > clock_timestamp() - make_interval(secs => :w)
                        """
                    ),
                    {"sid": student_id, "w": window_seconds},
                )
            ).one()
            used = int(row.n)
            if used >= limit:
                wait = (row.oldest - row.now_ts).total_seconds() + window_seconds
                return RateDecision(False, used, limit, max(1, math.ceil(wait)))
            await session.execute(
                text("INSERT INTO assistant_rate_events (student_id) VALUES (:sid)"),
                {"sid": student_id},
            )
            # Keep the table small: drop this student's rows far outside the window.
            await session.execute(
                text(
                    "DELETE FROM assistant_rate_events WHERE student_id = :sid "
                    "AND requested_at < clock_timestamp() - make_interval(secs => :w)"
                ),
                {"sid": student_id, "w": window_seconds * 10},
            )
            return RateDecision(True, used + 1, limit, 0)
