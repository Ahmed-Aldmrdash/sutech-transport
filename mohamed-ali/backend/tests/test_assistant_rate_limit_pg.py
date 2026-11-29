"""Limiter tests against a REAL throwaway Postgres (pgserver), never the team's database.

Skipped when pgserver is not installed. Run: pip install pgserver
No AI, no network. Proves the count-and-insert is atomic across concurrent connections.
"""
import asyncio
import tempfile
import unittest
from uuid import uuid4

try:
    import pgserver
except Exception:  # pragma: no cover
    pgserver = None

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.modules.assistant.rate_limit import DDL, admit


@unittest.skipIf(pgserver is None, "pgserver not installed")
class LimiterPgTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.dir = tempfile.mkdtemp()
        self.server = pgserver.get_server(self.dir)
        uri = self.server.get_uri()  # postgresql://postgres:@/postgres?host=/dir
        host = uri.split("host=")[1]
        self.engine = create_async_engine(
            f"postgresql+asyncpg://postgres@/postgres?host={host}", pool_size=30, max_overflow=30
        )
        self.Session = async_sessionmaker(self.engine, expire_on_commit=False)
        async with self.engine.begin() as c:
            for stmt in DDL.split(";"):
                if stmt.strip():
                    await c.execute(text(stmt))

    async def asyncTearDown(self):
        await self.engine.dispose()
        self.server.cleanup()

    async def one(self, sid, **kw):
        return await admit(self.Session, sid, **kw)

    async def test_concurrent_burst_admits_exactly_limit(self):
        sid = uuid4()
        res = await asyncio.gather(*[self.one(sid) for _ in range(60)])
        self.assertEqual(sum(r.allowed for r in res), 20)
        denied = [r for r in res if not r.allowed]
        self.assertEqual(len(denied), 40)
        self.assertTrue(all(1 <= r.retry_after_seconds <= 60 for r in denied))

    async def test_refused_requests_are_not_recorded(self):
        sid = uuid4()
        for _ in range(25):
            await self.one(sid)
        async with self.Session() as s:
            n = (await s.execute(text("select count(*) from assistant_rate_events where student_id=:s"), {"s": sid})).scalar()
        self.assertEqual(n, 20)

    async def test_students_are_independent(self):
        a, b = uuid4(), uuid4()
        for _ in range(20):
            await self.one(a)
        self.assertFalse((await self.one(a)).allowed)
        self.assertTrue((await self.one(b)).allowed)

    async def test_window_slides(self):
        sid = uuid4()
        for _ in range(3):
            self.assertTrue((await self.one(sid, limit=3, window_seconds=1.0)).allowed)
        self.assertFalse((await self.one(sid, limit=3, window_seconds=1.0)).allowed)
        await asyncio.sleep(1.2)
        self.assertTrue((await self.one(sid, limit=3, window_seconds=1.0)).allowed)

    async def test_retry_after_reports_time_until_oldest_expires(self):
        sid = uuid4()
        for _ in range(2):
            await self.one(sid, limit=2, window_seconds=30)
        r = await self.one(sid, limit=2, window_seconds=30)
        self.assertFalse(r.allowed)
        self.assertTrue(28 <= r.retry_after_seconds <= 30)

    async def test_two_separate_engines_share_the_limit(self):
        # Simulates two workers: independent connection pools, same database.
        uri = self.server.get_uri().split("host=")[1]
        other = create_async_engine(f"postgresql+asyncpg://postgres@/postgres?host={uri}")
        S2 = async_sessionmaker(other, expire_on_commit=False)
        sid = uuid4()

        async def via(S):
            return await admit(S, sid)

        try:
            res = await asyncio.gather(*[via(self.Session if i % 2 else S2) for i in range(40)])
        finally:
            await other.dispose()
        self.assertEqual(sum(r.allowed for r in res), 20)

    async def test_admission_persists_when_later_engine_call_fails(self):
        sid = uuid4()
        with self.assertRaises(RuntimeError):
            await self.one(sid)
            raise RuntimeError("engine down")  # the AI call fails AFTER admission
        async with self.Session() as s:
            n = (await s.execute(text("select count(*) from assistant_rate_events where student_id=:s"), {"s": sid})).scalar()
        self.assertEqual(n, 1)  # the failed attempt still counts

    async def test_does_not_touch_callers_pending_session_state(self):
        sid = uuid4()
        async with self.Session() as caller:
            await caller.execute(text("create temp table scratch(x int)"))
            await caller.execute(text("insert into scratch values (1)"))
            await self.one(sid)  # own session: must not commit or roll back the caller's work
            n = (await caller.execute(text("select count(*) from scratch"))).scalar()
            self.assertEqual(n, 1)
            await caller.rollback()  # caller can still roll back its own pending state
        async with self.Session() as s:
            m = (await s.execute(text("select count(*) from assistant_rate_events where student_id=:s"), {"s": sid})).scalar()
        self.assertEqual(m, 1)

    async def test_cancellation_releases_lock_and_records_nothing(self):
        sid = uuid4()
        # Hold the student's lock in another transaction so admit() blocks waiting for it.
        holder = self.Session()
        conn = await holder.connection()
        await holder.execute(text("select pg_advisory_xact_lock(hashtextextended(:k,0))"), {"k": f"assistant_rate:{sid}"})
        task = asyncio.create_task(self.one(sid))
        await asyncio.sleep(0.5)
        self.assertFalse(task.done())  # really blocked on the lock
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        await holder.rollback()
        await holder.close()
        # Lock is free and the cancelled call left no row: a full 20 are still admitted.
        res = await asyncio.gather(*[self.one(sid) for _ in range(25)])
        self.assertEqual(sum(r.allowed for r in res), 20)

    async def test_error_inside_transaction_rolls_back(self):
        sid = uuid4()
        async with self.engine.begin() as c:
            await c.execute(text("alter table assistant_rate_events rename column requested_at to requested_at_x"))
        try:
            with self.assertRaises(Exception):
                await self.one(sid)
        finally:
            async with self.engine.begin() as c:
                await c.execute(text("alter table assistant_rate_events rename column requested_at_x to requested_at"))
        self.assertTrue((await self.one(sid)).allowed)  # lock was released; table usable


if __name__ == "__main__":
    unittest.main()
