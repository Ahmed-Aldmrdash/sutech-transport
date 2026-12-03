"""Attendance period cap: at most 31 days counted inclusively.
Source: frontend/src/features/reports/mock.ts (daysBetween(from, to) >= ATTENDANCE_MAX_DAYS raises
REPORT_RANGE_TOO_LONG) with ATTENDANCE_MAX_DAYS = 31 in schema.ts. Fake repository only."""
import asyncio
import unittest
import uuid
from datetime import date, timedelta

from app.modules.reports.schemas import ReportQueryParams
from app.modules.reports.service import ReportsDomainError, ReportsService


class FakeRepo:
    async def line_exists(self, code):
        return True

    async def fetch_attendance_rows(self, **kw):
        return []


def run(**params):
    return asyncio.run(ReportsService(FakeRepo()).generate_report(
        actor_id=uuid.uuid4(), actor_role="super_admin", raw_report_type="attendance",
        params=ReportQueryParams(**params)))


class Attendance31(unittest.TestCase):
    def test_31_days_inclusive_allowed_32_rejected(self):
        to = date(2026, 11, 30)
        run(**{"from": to - timedelta(days=30), "to": to})
        with self.assertRaises(ReportsDomainError) as ctx:
            run(**{"from": to - timedelta(days=31), "to": to})
        self.assertEqual(ctx.exception.code, "REPORT_RANGE_TOO_LONG")


if __name__ == "__main__":
    unittest.main()
