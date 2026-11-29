"""The payments report writes status and method text cells in the request's language.

Sources: agreement "Reports (changes to Report export)" (labels, summary and text cells in the
request's language) and frontend/src/features/reports/mock.ts (PAYMENT_STATUS, PAYMENT_METHOD).
Fake repository only. Also proves the summary still counts by the raw status.
"""
import asyncio
import io
import unittest
import uuid
from datetime import date, datetime, timezone

import openpyxl

from app.modules.reports.schemas import ReportQueryParams
from app.modules.reports.service import ReportsService

ROWS = [
    {"paid_on": date(2026, 11, 3), "reference_number": "NBE-1", "student_id": "2023001",
     "student_name": "سيف", "line_code": "4", "method": "bank_transfer",
     "amount_piasters": 125000, "status": "approved", "reviewed_by": "منى"},
    {"paid_on": date(2026, 11, 9), "reference_number": "POS-2", "student_id": "2023002",
     "student_name": "ميادة", "line_code": "7", "method": "card_at_office",
     "amount_piasters": 125000, "status": "pending_review", "reviewed_by": None},
    {"paid_on": date(2026, 11, 10), "reference_number": "NBE-3", "student_id": "2023003",
     "student_name": "عمر", "line_code": "4", "method": "some_new_method",
     "amount_piasters": 1000, "status": "on_hold", "reviewed_by": None},
]


class FakeRepo:
    async def fetch_payments_rows(self, **kw):
        return [dict(row) for row in ROWS]

    async def create_report_export(self, **kw):
        class Rec:
            id = uuid.uuid4()
        return Rec()

    async def complete_report_export(self, record):
        return None

    async def append_audit_log(self, **kw):
        return None


def run(lang="ar", fmt="json"):
    return asyncio.run(
        ReportsService(FakeRepo()).generate_report(
            actor_id=uuid.uuid4(), actor_role="finance", raw_report_type="payments",
            params=ReportQueryParams(format=fmt), lang=lang,
        )
    )


class JsonRows(unittest.TestCase):
    def test_arabic_labels(self):
        rows = run("ar").rows
        self.assertEqual(rows[0]["status"], "اتقبل")
        self.assertEqual(rows[0]["method"], "تحويل بنكي")
        self.assertEqual(rows[1]["status"], "مستني المراجعة")
        self.assertEqual(rows[1]["method"], "فيزا في مكتب A045")

    def test_english_labels(self):
        rows = run("en").rows
        self.assertEqual(rows[0]["status"], "Approved")
        self.assertEqual(rows[0]["method"], "Bank transfer")
        self.assertEqual(rows[1]["status"], "Waiting for review")

    def test_unknown_values_are_left_alone(self):
        rows = run("ar").rows
        self.assertEqual(rows[2]["status"], "on_hold")
        self.assertEqual(rows[2]["method"], "some_new_method")

    def test_summary_still_counts_by_raw_status(self):
        out = run("en")
        values = [item.value for item in out.summary]
        self.assertEqual(values[0], "3")
        self.assertEqual(values[1], "1,250.00 EGP")
        self.assertEqual(values[2], "1,250.00 EGP")


class ExportFile(unittest.TestCase):
    def test_excel_status_cell_is_localized(self):
        data = run("ar", "xlsx").content
        ws = openpyxl.load_workbook(io.BytesIO(data)).active
        row = [r for r in ws.iter_rows(values_only=True) if r[1] == "NBE-1"][0]
        self.assertEqual(row[5], "تحويل بنكي")
        self.assertEqual(row[7], "اتقبل")


if __name__ == "__main__":
    unittest.main()
