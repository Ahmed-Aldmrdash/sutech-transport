"""Watchlist RiderStatusProvider on the real draft DDL (real PostgreSQL, fixture rows only).

Proves the mapping documented in app/modules/stats/draft_rider_status.py and that data faults raise named errors
instead of guessed statuses. Skips when pgserver is absent. The identity link (subscriptions.student_id is the
watchlist's Account.id) is the same unconfirmed assumption as the reports.
"""
from __future__ import annotations

import asyncio
import tempfile
import unittest
import uuid
from datetime import date

try:
    from test_reports_draft_schema_pg import HAVE_PG, _id, _load_drafts
except ImportError:  # run as a package
    from tests.test_reports_draft_schema_pg import HAVE_PG, _id, _load_drafts

if HAVE_PG:
    import pgserver  # type: ignore
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
    from sqlalchemy.orm import sessionmaker

DAY = "2026-11-10"


def _acc(i, ident, name):
    return (f"INSERT INTO auth_accounts (id, identifier, identifier_key, phone, name, role, is_active)"
            f" VALUES ('{i}', '{ident}', '{ident}', '{ident[-3:]}', '{name}', 'student', true)")


def _sub(i, student, term, line, stop, status="active"):
    return (f"INSERT INTO subscriptions (id, student_id, term_id, line_id, stop_id, status, price_piasters,"
            f" activated_at, created_at, updated_at) VALUES ('{i}', '{student}', '{term}', '{line}', '{stop}',"
            f" '{status}'::subscription_status, 1500000, '2026-11-01T06:00:00+00:00', now(), now())")


@unittest.skipUnless(HAVE_PG, "pgserver not installed in this environment")
class DraftRiderStatusTests(unittest.TestCase):
    def test_statuses(self) -> None:
        asyncio.run(self._run())

    async def _run(self) -> None:
        _load_drafts()
        from app.db.base import Base
        import app.modules.auth.models  # noqa: F401
        from app.modules.stats.draft_rider_status import DraftRiderStatusProvider
        from fastapi import HTTPException

        names = "term line line2 stop bus trip trip_ret a b c d e f g sub_a sub_b sub_c sub_d sub_e sub_f sub_g sub_h h".split()
        i = {k: _id() for k in names}
        rider = lambda trip, student, state, extra="": (  # noqa: E731
            f"INSERT INTO trip_riders (id, trip_id, student_id, stop_id, state, updated_at{', ' + extra.split('=')[0] if extra else ''})"
            f" VALUES ('{_id()}', '{trip}', '{student}', '{i['stop']}', '{state}'::rider_state, now(){', ' + extra.split('=')[1] if extra else ''})")
        stmts = [
            f"INSERT INTO terms (id, name, starts_on, ends_on, is_current, created_at)"
            f" VALUES ('{i['term']}', 'Nov', '2026-11-01', '2026-11-30', true, now())",
            f"INSERT INTO lines (id, code, ar_name, en_name, price_piasters, total_seats, arrival_campus_from,"
            f" arrival_campus_to, is_active, created_at, updated_at)"
            f" VALUES ('{i['line']}', '5', 'خط ٥', 'Line 5', 1500000, 0, '07:00', '09:00', true, now(), now())",
            f"INSERT INTO lines (id, code, ar_name, en_name, price_piasters, total_seats, arrival_campus_from,"
            f" arrival_campus_to, is_active, created_at, updated_at)"
            f" VALUES ('{i['line2']}', '6', 'خط ٦', 'Line 6', 1500000, 0, '07:00', '09:00', true, now(), now())",
            f"INSERT INTO stops (id, line_id, ar_name, en_name, stop_order, pickup_time)"
            f" VALUES ('{i['stop']}', '{i['line']}', 'المحطة', 'Stop', 1, '07:10')",
            f"INSERT INTO buses (id, plate_number, bus_code, bus_type, capacity, owner, is_spare, is_active, created_at, updated_at)"
            f" VALUES ('{i['bus']}', 'PL-1', 'B1', 'coaster', 28, 'university', false, true, now(), now())",
            f"INSERT INTO trips (id, line_id, bus_id, direction, service_date, status, departure_time, created_at)"
            f" VALUES ('{i['trip']}', '{i['line']}', '{i['bus']}', 'outbound'::trip_direction, '{DAY}',"
            f" 'in_progress'::trip_status, '07:10', now())",
            f"INSERT INTO trips (id, line_id, bus_id, direction, service_date, status, departure_time, created_at)"
            f" VALUES ('{i['trip_ret']}', '{i['line']}', '{i['bus']}', 'return'::trip_direction, '{DAY}',"
            f" 'not_started'::trip_status, '16:30', now())",
        ]
        for key, ident in (("a", "240100001"), ("b", "240100002"), ("c", "240100003"), ("d", "240100004"),
                           ("e", "240100005"), ("f", "240100006"), ("g", "240100007"), ("h", "240100008")):
            stmts.append(_acc(i[key], ident, key))
        # a..e on line 5 (outbound trip exists), f has no subscription, g on line 6 (no trip), h live but no rider row
        for key in "abcde":
            stmts.append(_sub(i["sub_" + key], i[key], i["term"], i["line"], i["stop"]))
        stmts.append(_sub(i["sub_g"], i["g"], i["term"], i["line2"], i["stop"]))
        stmts.append(_sub(i["sub_h"], i["h"], i["term"], i["line"], i["stop"]))
        stmts += [
            rider(i["trip"], i["a"], "waiting"),
            rider(i["trip"], i["b"], "boarded", "boarded_at=now()"),
            rider(i["trip"], i["c"], "boarded", "boarded_at=now()") ,
            rider(i["trip"], i["d"], "not_going"),
            rider(i["trip"], i["e"], "checked_out", "checked_out_at=now()"),
        ]
        stmts.append(f"UPDATE trip_riders SET arrived_at = now() WHERE student_id = '{i['c']}'")
        # the return trip must not be used for the morning status
        stmts.append(rider(i["trip_ret"], i["a"], "absent"))

        server = pgserver.get_server(tempfile.mkdtemp())  # type: ignore[attr-defined]
        host = server.get_uri().split("host=")[1]
        engine = create_async_engine(f"postgresql+asyncpg://postgres@/postgres?host={host}")
        try:
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
                for s in stmts:
                    await conn.execute(text(s))
            Session = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
            async with Session() as session:
                prov = DraftRiderStatusProvider(session)
                day = date(2026, 11, 10)
                U = uuid.UUID
                got = await prov.statuses([U(i[k]) for k in "abcdefg"], day)
                self.assertEqual({k: got[U(i[k])].status for k in "abcdeg"},
                                 {"a": "waiting", "b": "on_bus", "c": "arrived", "d": "not_going",
                                  "e": "checked_out", "g": "no_service"})
                self.assertNotIn(U(i["f"]), got)  # no subscription: the service maps absence to no_subscription
                self.assertEqual(got[U(i["a"])].line, "5")
                self.assertEqual(got[U(i["a"])].stop_name, "المحطة")
                self.assertEqual(got[U(i["a"])].pickup_time.strftime("%H:%M"), "07:10")
                self.assertIsNotNone(got[U(i["b"])].boarded_at)
                self.assertIsNotNone(got[U(i["e"])].checked_out_at)
                self.assertEqual(got[U(i["g"])].line, "6")
                # a live subscriber on a trip day with no roster row is a data fault, named
                with self.assertRaises(HTTPException) as cm:
                    await prov.statuses([U(i["h"])], day)
                self.assertEqual(cm.exception.detail["code"], "RIDER_ROW_MISSING")
                self.assertEqual(await prov.statuses([], day), {})
        finally:
            await engine.dispose()
            server.cleanup()


if __name__ == "__main__":
    unittest.main()
