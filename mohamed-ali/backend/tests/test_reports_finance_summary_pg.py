"""finance_summary SQL against the actual draft DDL (Shafiq's subscriptions/payments/requests and
operations drafts) on a real PostgreSQL. Skips without pgserver.

Pinned as assumptions, not facts: student key table = auth_accounts (drafts say `users`; the foundation
has auth_accounts), staff role string 'employee' (frontend roles.ts), not_paid = reserved/review_payment
subscriptions with no approved payment, refunds counted by request creation date in Cairo time and
attributed to a line only through requests.subscription_id.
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


def fixture(i):
    acc = lambda k, ident, role: (
        f"INSERT INTO auth_accounts (id, identifier, identifier_key, phone, name, role, is_active)"
        f" VALUES ('{i[k]}', '{ident}', '{ident}', '1', 'n', '{role}', true)")
    sub = lambda k, a, st, extra="": (
        f"INSERT INTO subscriptions (id, student_id, term_id, line_id, stop_id, status, price_piasters,"
        f" activated_at, created_at, updated_at) VALUES ('{i[k]}', '{i[a]}', '{i['term']}', '{i['line']}',"
        f" '{i['stop']}', '{st}'::subscription_status, 1500000, now(), now(), now())")
    pay = lambda s, a, amt, d, st: (
        f"INSERT INTO payments (id, subscription_id, student_id, method, reference_number, amount_piasters,"
        f" paid_on, payer_name, status, created_at) VALUES ('{_id()}', '{i[s]}', '{i[a]}',"
        f" 'bank_transfer'::payment_method, 'R-{_id()[:8]}', {amt}, '{d}', 'p', '{st}'::payment_status, now())")
    req = lambda ref, st, sub_k, created, amt: (
        f"INSERT INTO requests (id, reference, kind, status, student_id, subscription_id, language,"
        f" approved_refund_piasters, created_at, updated_at) VALUES ('{_id()}', '{ref}',"
        f" 'refund'::request_kind, '{st}'::request_status, '{i['a']}', "
        f"{('NULL' if sub_k is None else repr(i[sub_k]))}, 'ar', {amt}, '{created}', now())")
    return [
        f"INSERT INTO terms (id, name, starts_on, ends_on, is_current, created_at)"
        f" VALUES ('{i['term']}', 'Nov', '2026-11-01', '2026-11-30', true, now())",
        f"INSERT INTO lines (id, code, ar_name, en_name, price_piasters, total_seats, arrival_campus_from,"
        f" arrival_campus_to, is_active, created_at, updated_at)"
        f" VALUES ('{i['line']}', '5', 'خط ٥', 'Line 5', 1500000, 0, '07:00', '09:00', true, now(), now())",
        f"INSERT INTO lines (id, code, ar_name, en_name, price_piasters, total_seats, arrival_campus_from,"
        f" arrival_campus_to, is_active, created_at, updated_at)"
        f" VALUES ('{i['line2']}', '6', 'خط ٦', NULL, 1500000, 0, '07:00', '09:00', true, now(), now())",
        f"INSERT INTO stops (id, line_id, ar_name, en_name, stop_order, pickup_time)"
        f" VALUES ('{i['stop']}', '{i['line']}', 's', 's', 1, '07:10')",
        acc('a', '240100001', 'student'), acc('b', '240100002', 'student'),
        acc('c', '240100003', 'student'), acc('e', 'EMP-1', 'employee'),
        sub('sa', 'a', 'active'), sub('se', 'e', 'active'),
        sub('sb', 'b', 'reserved'), sub('sc', 'c', 'review_payment'),
        pay('sa', 'a', 1500000, '2026-11-10', 'approved'),
        pay('sa', 'a', 700000, '2026-10-20', 'approved'),   # outside the period
        pay('sc', 'c', 1500000, '2026-11-11', 'pending_review'),
        req('REQ-1', 'approved', 'sa', '2026-11-12T10:00:00+02:00', 375000),
        req('REQ-2', 'rejected', 'sa', '2026-11-13T10:00:00+02:00', 'NULL'),
        req('REQ-3', 'approved', 'sa', '2026-10-05T10:00:00+02:00', 100000),  # outside the period
        req('REQ-4', 'approved', None, '2026-11-14T10:00:00+02:00', 50000),   # no subscription: no line
    ]


@unittest.skipUnless(HAVE_PG, "pgserver not installed in this environment")
class FinanceSummaryDraftSchemaTests(unittest.TestCase):
    def test_finance_summary_against_draft_ddl(self) -> None:
        asyncio.run(self._run())

    async def _run(self) -> None:
        _load_drafts()
        from app.db.base import Base
        import app.modules.auth.models  # noqa: F401
        import app.modules.reports.models  # noqa: F401
        from app.modules.reports.repository import ReportsRepository

        ids = {k: _id() for k in "term line line2 stop a b c e sa sb sc se".split()}
        server = pgserver.get_server(tempfile.mkdtemp())  # type: ignore[attr-defined]
        host = server.get_uri().split("host=")[1]
        engine = create_async_engine(f"postgresql+asyncpg://postgres@/postgres?host={host}")
        try:
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
                for statement in fixture(ids):
                    await conn.execute(text(statement))
            Session = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
            async with Session() as session:
                repo = ReportsRepository(session)
                from fastapi import HTTPException
                from app.modules.reports import policy as rp

                period = dict(from_date=date(2026, 11, 1), to_date=date(2026, 11, 30))
                rp.configure(None)
                with self.assertRaises(HTTPException) as cm:
                    await repo.fetch_finance_summary_rows(line=None, **period)
                self.assertEqual((cm.exception.status_code, cm.exception.detail["policy"]), (503, "finance_staff_roles"))
                # TEST FIXTURE VALUES ONLY: these are not the owner's decisions.
                fixture_policy = dict(
                    finance_staff_roles=("employee",),
                    finance_not_paid_basis="reserved_without_approved_payment",
                    finance_refund_timestamp="requested_at",
                )
                rp.configure(rp.ReportsPolicy(**fixture_policy))
                # REQ-4 is a refund in the period with no subscription: the report refuses instead of dropping it.
                with self.assertRaises(HTTPException) as cm:
                    await repo.fetch_finance_summary_rows(line=None, **period)
                self.assertEqual((cm.exception.status_code, cm.exception.detail["code"]), (409, "REFUND_UNATTRIBUTED"))
                await session.execute(text("DELETE FROM requests WHERE reference = 'REQ-4'"))
                await session.commit()
                rows = await repo.fetch_finance_summary_rows(
                    line=None, from_date=date(2026, 11, 1), to_date=date(2026, 11, 30))
                by = {r["line"]: r for r in rows}
                self.assertEqual(sorted(by), ["5", "6"])
                five = by["5"]
                self.assertEqual(five["line_name"], "خط ٥")
                self.assertEqual(five["subscribers"], 1)        # A only; employee E rides free
                self.assertEqual(five["paid_count"], 1)         # October payment is outside the period
                self.assertEqual(five["collected"], 1500000)
                self.assertEqual(five["pending_review"], 1)     # C
                self.assertEqual(five["not_paid"], 2)           # B reserved, C review_payment (no approved)
                self.assertEqual(five["refunds_requested"], 2)  # REQ-1, REQ-2 (REQ-3 October, REQ-4 no line)
                self.assertEqual(five["refunds_approved"], 1)
                self.assertEqual(five["refunds_rejected"], 1)
                self.assertEqual(five["refunded"], 375000)
                self.assertEqual(five["net"], 1125000)
                six = by["6"]
                for key in ("subscribers", "paid_count", "collected", "pending_review", "not_paid",
                            "refunds_requested", "refunds_approved", "refunds_rejected", "refunded", "net"):
                    self.assertEqual(six[key], 0, key)
                english = await repo.fetch_finance_summary_rows(
                    line="5", from_date=date(2026, 11, 1), to_date=date(2026, 11, 30), lang="en")
                self.assertEqual([r["line"] for r in english], ["5"])
                self.assertEqual(english[0]["line_name"], "Line 5")
                fallback = await repo.fetch_finance_summary_rows(
                    line="6", from_date=date(2026, 11, 1), to_date=date(2026, 11, 30), lang="en")
                self.assertEqual(fallback[0]["line_name"], "خط ٦")  # no en_name: Arabic name
                # Other choices give different numbers: the policy really drives the query.
                rp.configure(rp.ReportsPolicy(**{**fixture_policy, "finance_staff_roles": ()}))
                self.assertEqual({r["line"]: r for r in await repo.fetch_finance_summary_rows(line=None, **period)}["5"]["subscribers"], 2)
                rp.configure(rp.ReportsPolicy(**{**fixture_policy, "finance_not_paid_basis": "active_without_approved_payment"}))
                five_active = {r["line"]: r for r in await repo.fetch_finance_summary_rows(line=None, **period)}["5"]
                self.assertEqual(five_active["not_paid"], 0)  # A (the only non-staff active) has an approved payment
                rp.configure(rp.ReportsPolicy(**{**fixture_policy, "finance_refund_timestamp": "handled_at"}))
                five_handled = {r["line"]: r for r in await repo.fetch_finance_summary_rows(line=None, **period)}["5"]
                self.assertEqual(five_handled["refunds_requested"], 0)  # fixture rows have no handled_at
        finally:
            from app.modules.reports import policy as rp
            rp.configure(None)
            await engine.dispose()
            server.cleanup()


if __name__ == "__main__":
    unittest.main()
