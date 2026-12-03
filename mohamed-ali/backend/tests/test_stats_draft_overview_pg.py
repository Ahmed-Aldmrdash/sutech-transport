"""DraftOverviewProvider on the real draft DDL (real PostgreSQL, fixture rows only). Skips without pgserver.

Proves the lines/trips/bus logic documented in app/modules/stats/draft_overview.py, the policy gate on `rode`,
the named errors, and that unbuilt sources answer 503 instead of empty data.
"""
from __future__ import annotations

import asyncio
import tempfile
import unittest
from datetime import date

try:
    from test_reports_draft_schema_pg import HAVE_PG, _id, _load_drafts
except ImportError:
    from tests.test_reports_draft_schema_pg import HAVE_PG, _id, _load_drafts

if HAVE_PG:
    import pgserver  # type: ignore
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
    from sqlalchemy.orm import sessionmaker

DAY, PREV = date(2026, 11, 10), date(2026, 11, 8)


@unittest.skipUnless(HAVE_PG, "pgserver not installed in this environment")
class DraftOverviewTests(unittest.TestCase):
    def test_overview(self) -> None:
        asyncio.run(self._run())

    async def _run(self) -> None:
        _load_drafts()
        from app.db.base import Base
        import app.modules.auth.models  # noqa: F401
        from fastapi import HTTPException
        from app.modules.reports import policy
        from app.modules.stats.draft_overview import DraftOverviewProvider
        from app.modules.stats.overview_service import OverviewService
        from datetime import datetime
        from zoneinfo import ZoneInfo

        i = {k: _id() for k in "l5 l6 l7 s5 bus1 bus2 bus3 drv1 drv2 t1 t2 t3 u".split()}
        accts = [_id() for _ in range(5)]
        line = lambda k, code, active: (  # noqa: E731
            f"INSERT INTO lines (id, code, ar_name, en_name, price_piasters, total_seats, arrival_campus_from,"
            f" arrival_campus_to, is_active, created_at, updated_at) VALUES ('{i[k]}', '{code}', 'خط {code}', 'L{code}',"
            f" 100, 0, '07:00', '09:00', {active}, now(), now())")
        bus = lambda k, plate, typ, drv: (  # noqa: E731
            f"INSERT INTO buses (id, plate_number, bus_code, bus_type, capacity, owner, default_driver_id, is_spare,"
            f" is_active, created_at, updated_at) VALUES ('{i[k]}', '{plate}', '{plate}', '{typ}'::bus_type, 28,"
            f" 'university', {drv}, false, true, now(), now())")
        drv = lambda k, n: (  # noqa: E731
            f"INSERT INTO drivers (id, full_name, phone_number, license_number, is_active, created_at, updated_at)"
            f" VALUES ('{i[k]}', '{n}', '010', 'L{n}', true, now(), now())")
        trip = lambda k, line_k, bus_k, drv_k, status, d: (  # noqa: E731
            f"INSERT INTO trips (id, line_id, bus_id, driver_id, direction, service_date, status, departure_time,"
            f" created_at) VALUES ('{i[k]}', '{i[line_k]}', '{i[bus_k]}', {drv_k}, 'outbound'::trip_direction,"
            f" '{d}', '{status}'::trip_status, '07:10', now())")
        stmts = [line("l5", "5", "true"), line("l6", "6", "true"), line("l7", "7", "false"),
                 f"INSERT INTO stops (id, line_id, ar_name, en_name, stop_order, pickup_time)"
                 f" VALUES ('{i['s5']}', '{i['l5']}', 'م', 'S', 1, '07:10')",
                 drv("drv1", "Omar"), drv("drv2", "Hany"),
                 bus("bus1", "AAA-111", "coaster", "NULL"), bus("bus2", "BBB-222", "large_bus", f"'{i['drv2']}'"),
                 bus("bus3", "CCC-333", "minibus", "NULL"),
                 trip("t1", "l5", "bus1", f"'{i['drv1']}'", "in_progress", DAY),
                 f"INSERT INTO line_assignments (id, line_id, bus_id, driver_id, starts_on, is_active, created_at)"
                 f" VALUES ('{_id()}', '{i['l6']}', '{i['bus2']}', NULL, '2026-01-01', true, now())",
                 f"INSERT INTO trip_delays (id, trip_id, minutes, reason, reported_by, reported_at)"
                 f" VALUES ('{_id()}', '{i['t1']}', 5, 'traffic'::delay_reason, '{i['u']}', now() - interval '1 hour')",
                 f"INSERT INTO trip_delays (id, trip_id, minutes, reason, reported_by, reported_at)"
                 f" VALUES ('{_id()}', '{i['t1']}', 12, 'traffic'::delay_reason, '{i['u']}', now())",
                 f"INSERT INTO trip_replacements (id, trip_id, old_bus_id, new_bus_id, reason, by_user_id, created_at)"
                 f" VALUES ('{_id()}', '{i['t1']}', '{i['bus3']}', '{i['bus1']}', 'breakdown'::replacement_reason,"
                 f" '{i['u']}', now())",
                 # an earlier service day on another line state: only the trips table decides service days
                 trip("t3", "l5", "bus1", f"'{i['drv1']}'", "ended", PREV)]
        for n, (a, st) in enumerate(zip(accts, ("waiting", "boarded", "checked_out", "not_going", "absent"))):
            stmts.append(f"INSERT INTO auth_accounts (id, identifier, identifier_key, phone, name, role, is_active)"
                         f" VALUES ('{a}', '2401000{n}', '2401000{n}', '0{n}', 'n{n}', 'student', true)")
            stmts.append(f"INSERT INTO trip_riders (id, trip_id, student_id, stop_id, state, updated_at)"
                         f" VALUES ('{_id()}', '{i['t1']}', '{a}', '{i['s5']}', '{st}'::rider_state, now())")
        server = pgserver.get_server(tempfile.mkdtemp())  # type: ignore[attr-defined]
        host = server.get_uri().split("host=")[1]
        engine = create_async_engine(f"postgresql+asyncpg://postgres@/postgres?host={host}")
        policy.configure(None)
        try:
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
                for s in stmts:
                    await conn.execute(text(s))
            Session = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
            async with Session() as session:
                prov = DraftOverviewProvider(session)
                # rode is a policy field: unset = 503 naming it, not a guessed count
                with self.assertRaises(HTTPException) as cm:
                    await prov.lines(DAY)
                self.assertEqual((cm.exception.status_code, cm.exception.detail["code"]), (503, "POLICY_REQUIRED"))
                policy.configure(policy.ReportsPolicy(rode_states=("boarded", "checked_out")))
                lines = {x.line.code: x for x in await prov.lines(DAY)}
                self.assertEqual(sorted(lines), ["5", "6"])  # inactive line 7 is not listed
                l5, l6 = lines["5"], lines["6"]
                self.assertEqual((l5.status, l5.subscribers, l5.rode, l5.not_going, l5.absent),
                                 ("in_progress", 5, 2, 1, 1))
                self.assertEqual((l5.bus.plate, l5.bus.bus_type, l5.bus.driver_name, l5.replaced, l5.delay_minutes),
                                 ("AAA-111", "coaster", "Omar", True, 12))
                self.assertEqual((l6.status, l6.subscribers, l6.bus.plate, l6.bus.driver_name, l6.replaced,
                                  l6.delay_minutes), ("no_service", 0, "BBB-222", "Hany", False, None))
                info = await prov.day_info(DAY)
                self.assertTrue(info.is_service_day)
                self.assertFalse((await prov.day_info(date(2026, 11, 9))).is_service_day)
                self.assertEqual((await prov.day_info(date(2026, 11, 9))).previous_service_day, PREV)
                # unbuilt sources answer 503 naming the source
                for name, args, src in (("emergencies", (DAY,), "sos"), ("events", (DAY,), "events"),
                                        ("violations_new", (DAY,), "violations"), ("queues", (), "office_queues")):
                    with self.assertRaises(HTTPException) as cm:
                        await getattr(prov, name)(*args)
                    self.assertEqual((cm.exception.status_code, cm.exception.detail["code"], cm.exception.detail["source"]),
                                     (503, "OVERVIEW_SOURCE_MISSING", src))
                # with owner-provided sources the service returns the full contract body
                async def none_(_d): return []
                async def zero(_d): return 0
                async def q():
                    from app.modules.stats.overview_schemas import OfficeQueues
                    return OfficeQueues(emergencies_open=0, gps_offline=0, requests_new=0, complaints_new=0, events_waiting=0)
                full = DraftOverviewProvider(session, emergencies=none_, events=none_, violations_new=zero, queues=q)
                now = datetime(2026, 11, 10, 12, tzinfo=ZoneInfo("Africa/Cairo"))
                out = await OverviewService(full, now).ops_overview(None)
                self.assertEqual((out.totals.lines, out.totals.lines_running, out.totals.lines_delayed,
                                  out.totals.subscribers, out.totals.rode), (2, 1, 1, 5, 2))
                # two outbound trips on one line: the contract has one bus per line, so a named error
                await session.execute(text(trip("t2", "l5", "bus2", "NULL", "not_started", DAY)))
                with self.assertRaises(HTTPException) as cm:
                    await prov.lines(DAY)
                self.assertEqual(cm.exception.detail["code"], "OVERVIEW_TRIP_AMBIGUOUS")
                await session.rollback()
                # a no_service line with two active assignments: named error
                await session.execute(text(
                    f"INSERT INTO line_assignments (id, line_id, bus_id, starts_on, is_active, created_at)"
                    f" VALUES ('{_id()}', '{i['l6']}', '{i['bus3']}', '2026-01-01', true, now())"))
                with self.assertRaises(HTTPException) as cm:
                    await prov.lines(DAY)
                self.assertEqual(cm.exception.detail["code"], "OVERVIEW_LINE_BUS_AMBIGUOUS")
                await session.rollback()
        finally:
            policy.configure(None)
            await engine.dispose()
            server.cleanup()


if __name__ == "__main__":
    unittest.main()
