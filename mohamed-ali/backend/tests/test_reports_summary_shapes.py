"""Summary and audit fields the frontend contract requires as strings. Fake repository only.

Sources: frontend/openapi.json (the agreement names it the source of truth for fields),
frontend/src/features/reports/schema.ts (summary value z.string()),
frontend/src/features/admin-system/schema.ts (audit target z.string()). The frontend parses every
response with these schemas and throws INVALID_RESPONSE on a mismatch, so a number where a string
belongs is a report page that cannot render.
"""
import asyncio
import json
import unittest
import uuid
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI

from app.modules.reports.router import router
from app.modules.reports.schemas import AuditQueryParams, ReportQueryParams
from app.modules.reports.service import ReportsService

CONTRACT = Path(__file__).resolve().parents[3] / "frontend" / "openapi.json"


class FakeRepo:
    async def fetch_roster_rows(self, **kw):
        return [{"line_code": "4", "line_name": "x"}]

    async def fetch_payments_rows(self, **kw):
        return [{"amount_piasters": 125000, "status": "approved"}]

    async def fetch_attendance_rows(self, **kw):
        return [{"rode_count": 10, "absent_count": 2, "not_going_count": 1}]

    async def fetch_seat_occupancy_rows(self, **kw):
        return [{"seats_total": 50, "subscribed_count": 40}]

    async def list_audit_logs(self, **kw):
        return (
            [
                {
                    "audit_id": uuid.uuid4(),
                    "at": datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc),
                    "area": "payments",
                    "action": "payment_approved",
                    "entity_id": None,
                    "changes": None,
                    "actor_name": None,
                    "actor_identifier": None,
                    "actor_role": None,
                }
            ],
            1,
        )


def report(report_type, role="super_admin", lang="en", **params):
    return asyncio.run(
        ReportsService(FakeRepo()).generate_report(
            actor_id=uuid.uuid4(),
            actor_role=role,
            raw_report_type=report_type,
            params=ReportQueryParams(**params),
            lang=lang,
        )
    )


class SummaryIsText(unittest.TestCase):
    def test_every_summary_value_is_a_string(self):
        for report_type in ("roster", "payments", "attendance", "seat_occupancy"):
            out = report(report_type)
            self.assertTrue(out.summary)
            for item in out.summary:
                self.assertIsInstance(item.value, str, f"{report_type}: {item.label}")
                self.assertTrue(item.value)

    def test_counts_are_written_out(self):
        out = report("seat_occupancy")
        values = [item.value for item in out.summary]
        self.assertIn("50", values)
        self.assertIn("40", values)
        self.assertTrue(values[-1].endswith("%"))

    def test_payments_money_is_written_out_once(self):
        approved = [item for item in report("payments").summary if "Approved" in item.label][0]
        self.assertEqual(approved.value, "1,250.00 EGP")
        self.assertEqual(approved.value.count("EGP"), 1)

    def test_arabic_money_uses_the_pound_sign_once(self):
        approved = [
            item for item in report("payments", role="finance", lang="ar").summary
            if "المعتمد" in item.label
        ][0]
        self.assertEqual(approved.value, "1,250.00 ج.م")
        self.assertEqual(approved.value.count("ج.م"), 1)


class AuditShape(unittest.TestCase):
    def test_target_is_a_string_when_there_is_nothing_to_show(self):
        out = asyncio.run(
            ReportsService(FakeRepo()).list_audit_logs(
                actor_role="super_admin", params=AuditQueryParams()
            )
        )
        self.assertEqual(out.items[0].target, "")


class RoleAccess(unittest.TestCase):
    """Agreement 289-296: roster = Transport, Finance, Secretary General; payments = Finance, SG only."""

    def test_finance_can_open_the_roster(self):
        self.assertEqual(report("roster", role="finance").type, "roster")

    def test_finance_catalog_lists_the_roster(self):
        catalog = ReportsService(FakeRepo()).get_catalog_for_role(role="finance")
        self.assertIn("roster", [item.type for item in catalog.items])

    def test_transport_still_cannot_open_payments(self):
        with self.assertRaises(Exception) as caught:
            report("payments", role="transport_admin")
        self.assertEqual(getattr(caught.exception, "status_code", 0), 403)

    def test_a_role_outside_the_table_gets_403(self):
        with self.assertRaises(Exception) as caught:
            report("roster", role="clinic")
        self.assertEqual(getattr(caught.exception, "status_code", 0), 403)


class RouterSchema(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        app = FastAPI()
        app.include_router(router, prefix="/api/v1")
        cls.schemas = app.openapi()["components"]["schemas"]

    def test_summary_value_is_a_string(self):
        self.assertEqual(self.schemas["ReportSummaryItem"]["properties"]["value"]["type"], "string")

    def test_audit_target_is_a_string(self):
        target = self.schemas["AuditLogItemResponse"]["properties"]["target"]
        self.assertEqual(target.get("type"), "string")

    def test_audit_list_has_one_total(self):
        props = self.schemas["AuditLogListResponse"]["properties"]
        self.assertEqual(list(props).count("total"), 1)


@unittest.skipUnless(CONTRACT.is_file(), "frontend/openapi.json not in this checkout")
class ContractFile(unittest.TestCase):
    """The same fields, read from the contract file the agreement names."""

    @classmethod
    def setUpClass(cls):
        cls.contract = json.loads(CONTRACT.read_text(encoding="utf-8"))

    def test_contract_summary_value_is_a_string(self):
        schema = self.contract["paths"]["/api/v1/admin/reports/{type}"]["get"]["responses"]["200"][
            "content"
        ]["application/json"]["schema"]
        self.assertEqual(
            schema["properties"]["summary"]["items"]["properties"]["value"]["type"], "string"
        )

    def test_contract_audit_target_is_a_string(self):
        audit = self.contract["paths"]["/api/v1/admin/audit"]["get"]["responses"]["200"]["content"][
            "application/json"
        ]["schema"]
        self.assertEqual(
            audit["properties"]["items"]["items"]["properties"]["target"]["type"], "string"
        )


if __name__ == "__main__":
    unittest.main()
