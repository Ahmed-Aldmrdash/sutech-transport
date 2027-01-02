"""GET /admin/audit?q= (agreement line 607, frontend openapi: q, max 60 characters).
Wiring only, with a fake repository; the SQL itself was run on a real Postgres in the sandbox."""
import asyncio
import unittest

from pydantic import ValidationError

from app.modules.reports.schemas import AuditQueryParams
from app.modules.reports.service import ReportsService


class FakeRepo:
    def __init__(self):
        self.kw = None

    async def list_audit_logs(self, **kw):
        self.kw = kw
        return [], 0


class AuditSearchQ(unittest.TestCase):
    def test_q_reaches_the_repository(self):
        repo = FakeRepo()
        asyncio.run(ReportsService(repo).list_audit_logs(
            actor_role="super_admin", params=AuditQueryParams(q="ADM-1", page=2)))
        self.assertEqual(repo.kw["q"], "ADM-1")
        # The service reads every matching row and pages after dropping internal actions.
        self.assertEqual(repo.kw["page"], 1)

    def test_q_is_optional(self):
        repo = FakeRepo()
        asyncio.run(ReportsService(repo).list_audit_logs(actor_role="super_admin", params=AuditQueryParams()))
        self.assertIsNone(repo.kw["q"])

    def test_q_longer_than_60_is_rejected(self):
        AuditQueryParams(q="x" * 60)
        with self.assertRaises(ValidationError):
            AuditQueryParams(q="x" * 61)


if __name__ == "__main__":
    unittest.main()
