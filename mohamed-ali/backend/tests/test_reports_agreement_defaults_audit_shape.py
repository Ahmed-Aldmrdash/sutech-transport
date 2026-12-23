"""Source-settled report defaults and audit response shape. Fake repository only.
Sources: agreement 'Reports (changes to Report export)' (default period), frontend/openapi.json
(/admin/audit area enum and response items,total,page,page_size), frontend reports mock (week starts Sunday)."""
import asyncio
import unittest
import uuid
from datetime import date, datetime, time, timezone
from unittest import mock

from app.modules.reports import service as svc
from app.modules.reports.schemas import AuditArea, AuditLogListResponse, AuditQueryParams, ReportQueryParams
from app.modules.reports.service import ReportsService


class FakeRepo:
    async def line_exists(self, code):
        return True

    async def fetch_payments_rows(self, **kw):
        return []

    async def fetch_seat_occupancy_rows(self, **kw):
        return []

    async def fetch_attendance_rows(self, **kw):
        return []

    async def list_audit_logs(self, **kw):
        return [], 0


def gen(report, today, **params):
    fixed = datetime.combine(today, time(12, 0), tzinfo=timezone.utc)

    with mock.patch.object(svc, "now_cairo", lambda: fixed):
        return asyncio.run(ReportsService(FakeRepo()).generate_report(
            actor_id=uuid.uuid4(), actor_role="super_admin", raw_report_type=report,
            params=ReportQueryParams(**params)))


class Defaults(unittest.TestCase):
    def test_month_so_far(self):
        for report in ("payments", "seat_occupancy"):
            out = gen(report, date(2026, 11, 29))
            self.assertEqual((out.filters.from_date, out.filters.to_date), (date(2026, 11, 1), date(2026, 11, 29)))

    def test_attendance_week_starts_sunday(self):
        # 2026-11-29 is a Sunday: the week so far is that day only.
        out = gen("attendance", date(2026, 11, 29))
        self.assertEqual(out.filters.from_date, date(2026, 11, 29))
        # 2026-12-02 is a Wednesday: the week started Sunday 2026-11-29.
        out = gen("attendance", date(2026, 12, 2))
        self.assertEqual(out.filters.from_date, date(2026, 11, 29))
        # Saturday 2026-12-05: still the same Sunday-based week.
        self.assertEqual(gen("attendance", date(2026, 12, 5)).filters.from_date, date(2026, 11, 29))

    def test_only_to_before_default_from(self):
        out = gen("payments", date(2026, 11, 29), to=date(2026, 10, 15))
        self.assertEqual((out.filters.from_date, out.filters.to_date), (date(2026, 10, 15), date(2026, 10, 15)))


class AuditShape(unittest.TestCase):
    def test_areas_from_openapi(self):
        for a in ("payments", "requests", "violations", "announcements", "emergencies", "events",
                  "users", "timetable", "booking", "discipline", "lines", "fleet"):
            self.assertIn(a, AuditArea.__args__)

    def test_list_response_has_total_page_page_size(self):
        out = asyncio.run(ReportsService(FakeRepo()).list_audit_logs(
            actor_role="super_admin", params=AuditQueryParams(page=2, page_size=25)))
        data = out.model_dump()
        self.assertEqual((data["total"], data["page"], data["page_size"]), (0, 2, 25))
        self.assertIn("total", AuditLogListResponse.model_fields)


if __name__ == "__main__":
    unittest.main()
