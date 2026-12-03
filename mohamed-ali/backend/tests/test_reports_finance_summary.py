"""finance_summary (contract: openapi report type enum; frontend reports/schema.ts REPORT_ACCESS).
Fake repository only. Role strings below are the backend's real role values in
ROLE_REPORT_PERMISSIONS, not display labels. Finance + Secretary General + super admin may open it;
transport_admin may not (frontend REPORT_ACCESS and commit 6108b21)."""
import asyncio
import unittest
import uuid

from app.modules.reports.schemas import ReportQueryParams
from app.modules.reports.service import (
    ROLE_REPORT_PERMISSIONS, ReportsDomainError, ReportsService,
)

ROW = {
    "line": "5", "line_name": "x", "subscribers": 4, "paid_count": 3, "collected": 4500000,
    "pending_review": 1, "not_paid": 2, "refunds_requested": 1, "refunds_approved": 1,
    "refunds_rejected": 0, "refunded": 1125000, "net": 3375000,
}


class FakeRepo:
    async def line_exists(self, code):
        return True

    async def fetch_finance_summary_rows(self, **kw):
        return [dict(ROW), dict(ROW, line="6")]

    async def create_report_export(self, **kw):
        return type("E", (), {"id": uuid.uuid4()})()

    async def complete_report_export(self, e):
        return None

    async def append_audit_log(self, **kw):
        self.audit = kw


def run(role, lang="en", **p):
    return asyncio.run(ReportsService(FakeRepo()).generate_report(
        actor_id=uuid.uuid4(), actor_role=role, raw_report_type="finance_summary",
        params=ReportQueryParams(**p), lang=lang))


class FinanceSummary(unittest.TestCase):
    def test_role_matrix_uses_real_role_values(self):
        allowed = {r for r, t in ROLE_REPORT_PERMISSIONS.items() if "finance_summary" in t}
        self.assertEqual(allowed, {"super_admin", "finance", "secretary_general"})

    def test_transport_admin_is_forbidden(self):
        with self.assertRaises(ReportsDomainError) as ctx:
            run("transport_admin")
        self.assertEqual((ctx.exception.status_code, ctx.exception.code), (403, "FORBIDDEN"))

    def test_columns_match_contract_and_total_row_is_last(self):
        out = run("finance")
        keys = [c.key for c in out.columns]
        self.assertEqual(keys, ["line", "line_name", "subscribers", "paid_count", "collected",
                                "pending_review", "not_paid", "refunds_requested",
                                "refunds_approved", "refunds_rejected", "refunded", "net"])
        self.assertEqual({c.key: c.kind for c in out.columns}["collected"], "money")
        last = out.rows[-1]
        self.assertEqual(last["line"], "Total")
        self.assertEqual(last["collected"], 9000000)
        self.assertEqual(last["net"], last["collected"] - last["refunded"])
        for row in out.rows:
            self.assertEqual(set(row), set(keys))

    def test_summary_values_are_strings(self):
        out = run("secretary_general", lang="ar")
        self.assertEqual([i.value for i in out.summary][:3],
                         ["90,000.00 ج.م", "22,500.00 ج.م", "67,500.00 ج.م"])
        self.assertEqual(out.rows[-1]["line"], "الإجمالي")

    def test_exports_are_written_to_audit_with_report_type(self):
        repo = FakeRepo()
        for fmt in ("xlsx", "pdf"):
            res = asyncio.run(ReportsService(repo).generate_report(
                actor_id=uuid.uuid4(), actor_role="finance", raw_report_type="finance_summary",
                params=ReportQueryParams(format=fmt), lang="en"))
            self.assertTrue(res.filename.startswith("sutech_finance_summary_all_"))
            self.assertGreater(len(res.content), 500)
            self.assertEqual(repo.audit["changes"]["report_type"], "finance_summary")


if __name__ == "__main__":
    unittest.main()
