"""Reports SQL against the actual draft DDL on a real PostgreSQL.

What this proves and what it does not:
- It builds the schema from the operations/subscriptions drafts that the distribution
  document names as the base (Shafiq's Postgres draft, 29 endpoints, Nabil's rules added
  on top), then runs the real repository queries and checks the rows against what the
  contract and the agreement say the reports must contain.
- Two values are still open, and this file pins them as assumptions rather than facts:
  the student key table (schema_map.STUDENT_TABLE) and whether checked_out counts as
  rode (schema_map.RODE_STATES). If either is confirmed differently, these tests change
  with the mapping, not with the queries.

Known limitations, pinned rather than hidden:
- A suspended student is subscribed but neither rode nor absent. The drafts carry no
  subscription suspension period, only the current status plus activated_at/cancelled_at,
  so a past suspension cannot be reconstructed; the row counts them in the denominator
  and in none of the numerators.
- Seat capacity comes from the line's CURRENT active assignments. For a past report range
  that is today's assignment, not the buses that ran then; the distribution says Nabil
  provides a capacity function per line, and that function is the right source once it
  exists.

Skips when pgserver is not installed, so the user's suite is unaffected.
"""
from __future__ import annotations

import asyncio
import importlib.util
import sys
import tempfile
import unittest
import uuid
from datetime import date
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
DRAFTS = BACKEND / "submission_drafts" / "ahmed-shafiq"

try:
    import pgserver  # type: ignore
    from sqlalchemy import text  # noqa: F401
    from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
    from sqlalchemy.orm import sessionmaker

    HAVE_PG = True
except Exception:  # pragma: no cover - environment without pgserver
    HAVE_PG = False


def _load_drafts() -> None:
    """Import the two draft modules so their models register on the shared Base."""
    import types

    if "cryptography" not in sys.modules:
        for name in (
            "cryptography",
            "cryptography.exceptions",
            "cryptography.hazmat",
            "cryptography.hazmat.primitives",
            "cryptography.hazmat.primitives.asymmetric",
            "cryptography.hazmat.primitives.asymmetric.ed25519",
        ):
            sys.modules[name] = types.ModuleType(name)
        sys.modules["cryptography.exceptions"].InvalidSignature = Exception  # type: ignore[attr-defined]
        sys.modules[
            "cryptography.hazmat.primitives.asymmetric.ed25519"
        ].Ed25519PrivateKey = object  # type: ignore[attr-defined]

    if str(BACKEND) not in sys.path:
        sys.path.insert(0, str(BACKEND))

    for module_name, file_name in (
        ("draft_operations", "ahmed_shafiq_operations.py"),
        ("draft_subs", "ahmed_subscriptions_payments.py"),
    ):
        if module_name in sys.modules:
            continue
        spec = importlib.util.spec_from_file_location(module_name, DRAFTS / file_name)
        module = importlib.util.module_from_spec(spec)
        sys.modules[module_name] = module
        spec.loader.exec_module(module)  # type: ignore[union-attr]


def _id() -> str:
    return str(uuid.uuid4())


FIXTURE_SQL: list[str] = []


def build_fixture_sql(ids: dict[str, str]) -> list[str]:
    term_oct, term_nov = ids["term_oct"], ids["term_nov"]
    line, stop1, stop2 = ids["line"], ids["stop1"], ids["stop2"]
    bus1, bus2 = ids["bus1"], ids["bus2"]
    la1, la2 = ids["la1"], ids["la2"]
    trip_a, trip_b = ids["trip_a"], ids["trip_b"]
    s_a, s_b, s_c, s_d, s_f = ids["sa"], ids["sb"], ids["sc"], ids["sd"], ids["sf"]
    sub_e = ids["sub_e"]
    acc_e = ids["acc_e"]
    acc_a, acc_b, acc_c, acc_d, acc_f, office = (
        ids["acc_a"],
        ids["acc_b"],
        ids["acc_c"],
        ids["acc_d"],
        ids["acc_f"],
        ids["office"],
    )
    sub_a, sub_b, sub_c, sub_d, sub_f = (
        ids["sub_a"],
        ids["sub_b"],
        ids["sub_c"],
        ids["sub_d"],
        ids["sub_f"],
    )
    pay = ids["payment"]

    return [
        # terms: October and November 2026
        f"INSERT INTO terms (id, name, starts_on, ends_on, is_current, created_at)"
        f" VALUES ('{term_oct}', 'Oct 2026', '2026-10-01', '2026-10-31', false, now())",
        f"INSERT INTO terms (id, name, starts_on, ends_on, is_current, created_at)"
        f" VALUES ('{term_nov}', 'Nov 2026', '2026-11-01', '2026-11-30', true, now())",
        # one line, total_seats deliberately wrong so the test proves it is not used
        f"INSERT INTO lines (id, code, ar_name, en_name, price_piasters, total_seats,"
        f" arrival_campus_from, arrival_campus_to, is_active, created_at, updated_at)"
        f" VALUES ('{line}', '5', 'خط ٥', 'Line 5', 1500000, 999, '07:00', '09:00', true, now(), now())",
        f"INSERT INTO stops (id, line_id, ar_name, en_name, stop_order, pickup_time)"
        f" VALUES ('{stop1}', '{line}', 'المحطة الأولى', 'First stop', 1, '07:10')",
        f"INSERT INTO stops (id, line_id, ar_name, en_name, stop_order, pickup_time)"
        f" VALUES ('{stop2}', '{line}', 'المحطة التانية', 'Second stop', 2, '07:25')",
        # two buses assigned to the same line: capacity must come from here
        f"INSERT INTO buses (id, plate_number, bus_code, bus_type, capacity, owner, is_spare, is_active, created_at, updated_at)"
        f" VALUES ('{bus1}', 'PL-1', 'B1', 'coaster', 14, 'university', false, true, now(), now())",
        f"INSERT INTO buses (id, plate_number, bus_code, bus_type, capacity, owner, is_spare, is_active, created_at, updated_at)"
        f" VALUES ('{bus2}', 'PL-2', 'B2', 'large_bus', 28, 'abu_el_hol', false, true, now(), now())",
        f"INSERT INTO line_assignments (id, line_id, bus_id, starts_on, ends_on, is_active, created_at)"
        f" VALUES ('{la1}', '{line}', '{bus1}', '2026-11-01', NULL, true, now())",
        f"INSERT INTO line_assignments (id, line_id, bus_id, starts_on, ends_on, is_active, created_at)"
        f" VALUES ('{la2}', '{line}', '{bus2}', '2026-11-01', NULL, true, now())",
        # accounts: five students and one office reviewer
        f"INSERT INTO auth_accounts (id, identifier, identifier_key, phone, name, role, is_active)"
        f" VALUES ('{acc_a}', '240100001', '240100001', '1', 'أحمد', 'student', true)",
        f"INSERT INTO auth_accounts (id, identifier, identifier_key, phone, name, role, is_active)"
        f" VALUES ('{acc_b}', '240100002', '240100002', '2', 'منى', 'student', true)",
        f"INSERT INTO auth_accounts (id, identifier, identifier_key, phone, name, role, is_active)"
        f" VALUES ('{acc_c}', '240100003', '240100003', '3', 'سارة', 'student', true)",
        f"INSERT INTO auth_accounts (id, identifier, identifier_key, phone, name, role, is_active)"
        f" VALUES ('{acc_d}', '240100004', '240100004', '4', 'خالد', 'student', true)",
        f"INSERT INTO auth_accounts (id, identifier, identifier_key, phone, name, role, is_active)"
        f" VALUES ('{acc_f}', '240100005', '240100005', '5', 'هدى', 'student', true)",
        f"INSERT INTO auth_accounts (id, identifier, identifier_key, phone, name, role, is_active)"
        f" VALUES ('{office}', 'SGO-1', 'sgo-1', '9', 'مشرف', 'secretary_general', true)",
        # subscriptions
        f"INSERT INTO subscriptions (id, student_id, term_id, line_id, stop_id, status,"
        f" price_piasters, activated_at, created_at, updated_at)"
        f" VALUES ('{sub_a}', '{acc_a}', '{term_nov}', '{line}', '{stop1}', 'active'::subscription_status,"
        f" 1500000, '2026-11-05T06:00:00+00:00', now(), now())",
        f"INSERT INTO subscriptions (id, student_id, term_id, line_id, stop_id, status,"
        f" price_piasters, activated_at, created_at, updated_at)"
        f" VALUES ('{sub_b}', '{acc_b}', '{term_nov}', '{line}', '{stop2}', 'active'::subscription_status,"
        f" 1500000, '2026-11-10T06:00:00+00:00', now(), now())",
        # cancelled on 8 Nov: counts on the 5th, not on the 12th
        f"INSERT INTO subscriptions (id, student_id, term_id, line_id, stop_id, status,"
        f" price_piasters, activated_at, cancelled_at, created_at, updated_at)"
        f" VALUES ('{sub_c}', '{acc_c}', '{term_nov}', '{line}', '{stop1}', 'cancelled'::subscription_status,"
        f" 1500000, '2026-11-01T06:00:00+00:00', '2026-11-08T09:00:00+00:00', now(), now())",
        # reserved, activates on the 20th: must not count for the 12th
        f"INSERT INTO subscriptions (id, student_id, term_id, line_id, stop_id, status,"
        f" price_piasters, activated_at, created_at, updated_at)"
        f" VALUES ('{sub_d}', '{acc_d}', '{term_nov}', '{line}', '{stop1}', 'reserved'::subscription_status,"
        f" 1500000, '2026-11-20T06:00:00+00:00', now(), now())",
        # October term only: must not count for November days
        f"INSERT INTO subscriptions (id, student_id, term_id, line_id, stop_id, status,"
        f" price_piasters, activated_at, created_at, updated_at)"
        f" VALUES ('{sub_f}', '{acc_f}', '{term_oct}', '{line}', '{stop1}', 'expired'::subscription_status,"
        f" 1500000, '2026-10-01T06:00:00+00:00', now(), now())",
        # trips on 5 Nov and 12 Nov
        f"INSERT INTO trips (id, line_id, bus_id, direction, service_date, status, departure_time, created_at)"
        f" VALUES ('{trip_a}', '{line}', '{bus1}', 'outbound'::trip_direction, '2026-11-05',"
        f" 'ended'::trip_status, '07:10', now())",
        f"INSERT INTO trips (id, line_id, bus_id, direction, service_date, status, departure_time, created_at)"
        f" VALUES ('{trip_b}', '{line}', '{bus1}', 'outbound'::trip_direction, '2026-11-12',"
        f" 'ended'::trip_status, '07:10', now())",
        # riders: 5 Nov - A absent, C checked out; 12 Nov - A boarded, B checked out
        f"INSERT INTO trip_riders (id, trip_id, student_id, stop_id, state, updated_at)"
        f" VALUES ('{_id()}', '{trip_a}', '{acc_a}', '{stop1}', 'absent'::rider_state, now())",
        f"INSERT INTO trip_riders (id, trip_id, student_id, stop_id, state, boarded_at, checked_out_at, updated_at)"
        f" VALUES ('{_id()}', '{trip_a}', '{acc_c}', '{stop1}', 'checked_out'::rider_state,"
        f" '2026-11-05T05:10:00+00:00', '2026-11-05T05:40:00+00:00', now())",
        f"INSERT INTO trip_riders (id, trip_id, student_id, stop_id, state, boarded_at, updated_at)"
        f" VALUES ('{_id()}', '{trip_b}', '{acc_a}', '{stop1}', 'boarded'::rider_state,"
        f" '2026-11-12T05:10:00+00:00', now())",
        f"INSERT INTO trip_riders (id, trip_id, student_id, stop_id, state, boarded_at, checked_out_at, updated_at)"
        f" VALUES ('{_id()}', '{trip_b}', '{acc_b}', '{stop2}', 'checked_out'::rider_state,"
        f" '2026-11-12T05:25:00+00:00', '2026-11-12T05:55:00+00:00', now())",
        # suspended on 12 Nov: subscribed that day, but the rider state is neither rode
        # nor absent, so the row neither counts them as rode nor removes them from the
        # denominator. A known gap, pinned on purpose (see the docstring).
        f"INSERT INTO auth_accounts (id, identifier, identifier_key, phone, name, role, is_active)"
        f" VALUES ('{acc_e}', '240100006', '240100006', '6', 'يوسف', 'student', true)",
        f"INSERT INTO subscriptions (id, student_id, term_id, line_id, stop_id, status,"
        f" price_piasters, activated_at, created_at, updated_at)"
        f" VALUES ('{sub_e}', '{acc_e}', '{term_nov}', '{line}', '{stop2}', 'active'::subscription_status,"
        f" 1500000, '2026-11-12T05:00:00+00:00', now(), now())",
        f"INSERT INTO trip_riders (id, trip_id, student_id, stop_id, state, updated_at)"
        f" VALUES ('{_id()}', '{trip_b}', '{acc_e}', '{stop2}', 'suspended'::rider_state, now())",
        # one approved payment for student A
        f"INSERT INTO payments (id, subscription_id, student_id, method, reference_number,"
        f" amount_piasters, paid_on, payer_name, status, reviewed_by, reviewed_at, created_at)"
        f" VALUES ('{pay}', '{sub_a}', '{acc_a}', 'bank_transfer'::payment_method, 'REF-1', 1500000,"
        f" '2026-11-10', 'أحمد', 'approved'::payment_status, '{office}', now(), now())",
    ]


@unittest.skipUnless(HAVE_PG, "pgserver not installed in this environment")
class DraftSchemaReportTests(unittest.TestCase):
    def test_reports_against_draft_ddl(self) -> None:
        asyncio.run(self._run())

    async def _run(self) -> None:
        _load_drafts()

        from app.db.base import Base
        import app.modules.auth.models  # noqa: F401  (auth_accounts)
        import app.modules.reports.models  # noqa: F401  (audit_logs, report_exports)
        from app.modules.reports.repository import ReportsRepository

        ids = {
            key: _id()
            for key in (
                "term_oct term_nov line stop1 stop2 bus1 bus2 la1 la2 trip_a trip_b "
                "sa sb sc sd sf se acc_a acc_b acc_c acc_d acc_e acc_f office sub_a "
                "sub_b sub_c sub_d sub_e sub_f payment"
            ).split()
        }

        server = pgserver.get_server(tempfile.mkdtemp())  # type: ignore[attr-defined]
        host = server.get_uri().split("host=")[1]
        engine = create_async_engine(f"postgresql+asyncpg://postgres@/postgres?host={host}")
        try:
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)

            # The draft predates the 16 Nov agreement update that added the `suspended`
            # rider state (agreement line 707). Adding it here is the migration the shared
            # model will need; without it the state cannot be stored at all.
            async with engine.connect() as conn:
                conn = await conn.execution_options(isolation_level="AUTOCOMMIT")
                await conn.execute(text("ALTER TYPE rider_state ADD VALUE IF NOT EXISTS 'suspended'"))

            async with engine.begin() as conn:
                for statement in build_fixture_sql(ids):
                    await conn.execute(text(statement))

            Session = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
            async with Session() as session:
                repo = ReportsRepository(session)

                self.assertTrue(await repo.line_exists("5"))
                self.assertFalse(await repo.line_exists("nope"))

                roster = await repo.fetch_roster_rows(line=None, lang="ar")
                self.assertEqual(
                    [row["student_id"] for row in roster],
                    ["240100001", "240100002", "240100006"],
                )
                self.assertEqual(
                    [row["pickup_time"].strftime("%H:%M") for row in roster],
                    ["07:10", "07:25", "07:25"],
                )
                self.assertEqual(roster[0]["line_code"], "5")
                self.assertEqual(roster[0]["line_name"], "خط ٥")
                self.assertEqual(roster[0]["student_name"], "أحمد")
                self.assertEqual(await repo.fetch_roster_rows(line="nope", lang="ar"), [])

                english = await repo.fetch_roster_rows(line="5", lang="en")
                self.assertEqual(english[0]["line_name"], "Line 5")
                self.assertEqual(english[0]["stop_name"], "First stop")

                # No owner policy set: roster and payments still answer, attendance and occupancy name what they need.
                from fastapi import HTTPException
                from app.modules.reports import policy as rp

                rp.configure(None)
                for call, need in (
                    (repo.fetch_attendance_rows(line=None, from_date=date(2026, 11, 1), to_date=date(2026, 11, 30)), "suspended_handling"),
                    (repo.fetch_seat_occupancy_rows(line=None, from_date=date(2026, 11, 5), to_date=date(2026, 11, 12)), "seat_capacity"),
                ):
                    with self.assertRaises(HTTPException) as cm:
                        await call
                    self.assertEqual(cm.exception.status_code, 503)
                    self.assertEqual(cm.exception.detail["code"], "POLICY_REQUIRED")
                    self.assertEqual(cm.exception.detail["policy"], need)
                rp.configure(rp.ReportsPolicy(suspended_handling="count_in_subscribers_only"))
                with self.assertRaises(HTTPException) as cm:
                    await repo.fetch_attendance_rows(line=None, from_date=date(2026, 11, 1), to_date=date(2026, 11, 30))
                self.assertEqual(cm.exception.detail["policy"], "rode_states")
                # TEST FIXTURE VALUES ONLY: these are not the owner's decisions.
                rp.configure(rp.ReportsPolicy(
                    rode_states=("boarded", "checked_out"),
                    suspended_handling="count_in_subscribers_only",
                    seat_capacity="current_assignments_only",
                ))
                with self.assertRaises(HTTPException) as cm:
                    await repo.fetch_seat_occupancy_rows(line=None, from_date=date(2026, 11, 5), to_date=date(2026, 11, 12))
                self.assertEqual(cm.exception.detail["code"], "CAPACITY_HISTORY_UNAVAILABLE")
                rp.configure(rp.ReportsPolicy(
                    rode_states=("boarded", "checked_out"),
                    suspended_handling="count_in_subscribers_only",
                    seat_capacity="current_assignments_for_history",
                ))
                attendance = await repo.fetch_attendance_rows(
                    line=None, from_date=date(2026, 11, 1), to_date=date(2026, 11, 30)
                )
                by_day = {row["service_date"]: row for row in attendance}
                self.assertEqual(sorted(by_day), [date(2026, 11, 5), date(2026, 11, 12)])

                fifth = by_day[date(2026, 11, 5)]
                self.assertEqual(fifth["subscribed_count"], 2)  # A and C were live
                self.assertEqual(fifth["rode_count"], 1)  # C, checked out
                self.assertEqual(fifth["absent_count"], 1)  # A
                self.assertEqual(float(fifth["attendance_rate"]), 50.0)

                twelfth = by_day[date(2026, 11, 12)]
                # A, B and E are live that day; C was cancelled on the 8th, D activates on
                # the 20th, F sits in the October term.
                self.assertEqual(twelfth["subscribed_count"], 3)
                self.assertEqual(twelfth["rode_count"], 2)  # A boarded, B checked out
                self.assertEqual(twelfth["absent_count"], 0)  # E is suspended: neither rode nor absent
                self.assertEqual(float(twelfth["attendance_rate"]), 66.7)

                payments = await repo.fetch_payments_rows(
                    line=None, from_date=date(2026, 11, 1), to_date=date(2026, 11, 30)
                )
                self.assertEqual(len(payments), 1)
                self.assertEqual(payments[0]["student_id"], "240100001")
                self.assertEqual(payments[0]["line_code"], "5")
                self.assertEqual(payments[0]["method"], "bank_transfer")
                self.assertEqual(payments[0]["status"], "approved")
                self.assertEqual(payments[0]["amount_piasters"], 1500000)
                self.assertEqual(payments[0]["reviewed_by"], "مشرف")

                occupancy = await repo.fetch_seat_occupancy_rows(
                    line=None, from_date=date(2026, 11, 5), to_date=date(2026, 11, 12)
                )
                self.assertEqual(len(occupancy), 1)
                row = occupancy[0]
                # two assigned buses 14 + 28; lines.total_seats is 999 and must not appear
                self.assertEqual(row["seats_total"], 42)
                self.assertEqual(row["subscribed_count"], 3)  # active now: A, B and E
                self.assertEqual(row["empty_seats"], 39)
                self.assertEqual(float(row["avg_daily_riders"]), 1.5)  # (1 + 2) / 2 days
                self.assertEqual(float(row["occupancy_rate"]), 7.1)
        finally:
            from app.modules.reports import policy as rp
            rp.configure(None)
            await engine.dispose()
            server.cleanup()


if __name__ == "__main__":
    unittest.main()
