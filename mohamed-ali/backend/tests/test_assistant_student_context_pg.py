"""student_context on the real draft DDL (real PostgreSQL, fixture rows only). Skips without pgserver.

Proves: only the allowed keys, no phone/email/national id, the HANDOFF status spelling, latest payment and open
requests only, no next_trip key, 2500-char cap, and None (not a guess) when the tables cannot be read.
"""
from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
import uuid

try:
    from test_reports_draft_schema_pg import HAVE_PG, _id, _load_drafts
except ImportError:
    from tests.test_reports_draft_schema_pg import HAVE_PG, _id, _load_drafts

if HAVE_PG:
    import pgserver  # type: ignore
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
    from sqlalchemy.orm import sessionmaker


@unittest.skipUnless(HAVE_PG, "pgserver not installed in this environment")
class StudentContextTests(unittest.TestCase):
    def test_context(self) -> None:
        asyncio.run(self._run())

    async def _run(self) -> None:
        _load_drafts()
        from app.db.base import Base
        import app.modules.auth.models  # noqa: F401
        from app.modules.assistant.student_context import build_student_context

        i = {k: _id() for k in "term line stop a b sub p1 p2 r1 r2 r3 bus tr tr0".split()}
        stmts = [
            f"INSERT INTO terms (id, name, starts_on, ends_on, is_current, created_at)"
            f" VALUES ('{i['term']}', 'Nov', '2026-11-01', '2026-11-30', true, now())",
            f"INSERT INTO lines (id, code, ar_name, en_name, price_piasters, total_seats, arrival_campus_from,"
            f" arrival_campus_to, is_active, created_at, updated_at)"
            f" VALUES ('{i['line']}', '5', 'المعادي', 'Maadi', 1500000, 0, '07:00', '09:00', true, now(), now())",
            f"INSERT INTO stops (id, line_id, ar_name, en_name, stop_order, pickup_time)"
            f" VALUES ('{i['stop']}', '{i['line']}', 'المحطة', 'Stop', 1, '07:10')",
            f"INSERT INTO auth_accounts (id, identifier, identifier_key, phone, name, role, is_active)"
            f" VALUES ('{i['a']}', '240100001', '240100001', '01012345678', 'أحمد', 'student', true)",
            f"INSERT INTO auth_accounts (id, identifier, identifier_key, phone, name, role, is_active)"
            f" VALUES ('{i['b']}', '240100002', '240100002', '01099999999', 'بلا بيانات', 'student', true)",
            f"INSERT INTO subscriptions (id, student_id, term_id, line_id, stop_id, status, price_piasters,"
            f" activated_at, created_at, updated_at) VALUES ('{i['sub']}', '{i['a']}', '{i['term']}', '{i['line']}',"
            f" '{i['stop']}', 'review_payment'::subscription_status, 1500000, null, now(), now())",
            f"INSERT INTO payments (id, subscription_id, user_id, method, reference_number, amount_piasters, paid_on,"
            f" payer_name, status, rejection_reason, created_at) VALUES ('{i['p1']}', '{i['sub']}', '{i['a']}',"
            f" 'bank_deposit'::payment_method, 'R1', 1500000, '2026-11-01', 'x', 'rejected'::payment_status,"
            f" 'الإيصال مش واضح', now() - interval '2 day')",
            f"INSERT INTO payments (id, subscription_id, user_id, method, reference_number, amount_piasters, paid_on,"
            f" payer_name, status, created_at) VALUES ('{i['p2']}', '{i['sub']}', '{i['a']}',"
            f" 'bank_deposit'::payment_method, 'R2', 1500000, '2026-11-02', 'x', 'pending_review'::payment_status, now())",
        ]
        stmts += [
            f"INSERT INTO buses (id, plate_number, bus_code, bus_type, capacity, owner, is_spare, is_active, created_at,"
            f" updated_at) VALUES ('{i['bus']}', 'PL-9', 'B9', 'coaster', 28, 'university', false, true, now(), now())",
            f"INSERT INTO trips (id, line_id, bus_id, direction, service_date, status, departure_time, created_at)"
            f" VALUES ('{i['tr']}', '{i['line']}', '{i['bus']}', 'outbound'::trip_direction,"
            f" (now() AT TIME ZONE 'Africa/Cairo')::date + 1, 'not_started'::trip_status, '07:05', now())",
            f"INSERT INTO trips (id, line_id, bus_id, direction, service_date, status, departure_time, created_at)"
            f" VALUES ('{i['tr0']}', '{i['line']}', '{i['bus']}', 'outbound'::trip_direction,"
            f" (now() AT TIME ZONE 'Africa/Cairo')::date - 1, 'ended'::trip_status, '07:05', now())",
        ]
        for k, kind, status in (("r1", "refund", "in_review"), ("r2", "complaint", "resolved"),
                                ("r3", "change_line", "submitted")):
            stmts.append(
                f"INSERT INTO requests (id, reference, kind, status, student_id, subscription_id, language, created_at,"
                f" updated_at) VALUES ('{i[k]}', 'REF-{k}', '{kind}'::request_kind, '{status}'::request_status,"
                f" '{i['a']}', '{i['sub']}', 'ar', now(), now())")
        server = pgserver.get_server(tempfile.mkdtemp())  # type: ignore[attr-defined]
        host = server.get_uri().split("host=")[1]
        engine = create_async_engine(f"postgresql+asyncpg://postgres@/postgres?host={host}")
        try:
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
                # The shared payment model uses user_id in the merged application.
                await conn.execute(text("ALTER TABLE payments RENAME COLUMN student_id TO user_id"))
                for s in stmts:
                    await conn.execute(text(s))
            Session = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
            async with Session() as session:
                ctx = await build_student_context(session, uuid.UUID(i["a"]))
                self.assertEqual(set(ctx), {"name", "subscription", "latest_payment", "open_requests"})
                self.assertEqual(ctx["subscription"], {"status": "payment_review", "line": "المعادي",
                                                       "stop": "المحطة", "price_egp": 15000})
                self.assertEqual(ctx["latest_payment"], {"status": "pending_review", "rejection_reason": None})
                self.assertEqual(sorted(r["type"] for r in ctx["open_requests"]), ["change_line", "refund"])
                blob = json.dumps(ctx, ensure_ascii=False)
                self.assertLessEqual(len(blob), 2500)
                for secret in ("01012345678", "240100001"):
                    self.assertNotIn(secret, blob)
                # a student with no rows: only the name, no invented keys
                self.assertEqual(await build_student_context(session, uuid.UUID(i["b"])), {"name": "بلا بيانات"})
            # an active subscription adds next_trip: tomorrow's trip, no ETA / campus_arrival keys, ended trip skipped
            async with Session() as s4:
                await s4.execute(text(f"UPDATE subscriptions SET status='active'::subscription_status WHERE id='{i['sub']}'"))
                nt = (await build_student_context(s4, uuid.UUID(i["a"])))["next_trip"]
                self.assertEqual(set(nt), {"service_date", "direction", "stop", "time", "status", "bus"})
                self.assertEqual((nt["direction"], nt["stop"], nt["time"], nt["status"], nt["bus"]),
                                 ("outbound", "المحطة", "07:10", "not_started", {"plate": "PL-9"}))
                await s4.rollback()
            # a team table that is not merged yet: None, logged, session still usable (rolled back)
            async with Session() as s2:
                await s2.execute(text("DROP TABLE requests CASCADE"))
                self.assertIsNone(await build_student_context(s2, uuid.UUID(i["a"])))
                self.assertEqual((await s2.execute(text("SELECT 1"))).scalar_one(), 1)
            # any other database error is NOT swallowed
            async with Session() as s3:
                real = s3.execute

                async def boom(stmt, *a, **k):
                    from sqlalchemy.exc import OperationalError
                    raise OperationalError("x", {}, Exception("connection lost"))
                s3.execute = boom  # type: ignore[method-assign]
                with self.assertRaises(Exception):
                    await build_student_context(s3, uuid.UUID(i["a"]))
                s3.execute = real  # type: ignore[method-assign]
        finally:
            server.cleanup()


if __name__ == "__main__":
    unittest.main()
