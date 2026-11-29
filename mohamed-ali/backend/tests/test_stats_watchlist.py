"""Watchlist: roles, date rule, model constraints. Fake service and fake account only.
The database behaviour (duplicate, 20 limit under 24 parallel requests, cascade) was run on a real
Postgres in the sandbox with dbtest_watchlist.py."""
import unittest
from datetime import date, timedelta
from types import SimpleNamespace
from unittest import mock
from uuid import uuid4

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from app.db.session import get_db_session
from app.modules.auth.dependencies import get_current_account, require_same_origin
from app.modules.stats import router as stats_router
from app.modules.stats import service as stats_service
from app.modules.stats.models import WATCHLIST_LIMIT, SgWatchEntry
from app.modules.stats.schemas import WatchlistResponse


class FakeService:
    def __init__(self):
        self.calls = []

    async def list(self, follower_id, day=None):
        self.calls.append(("list", follower_id, day))
        return WatchlistResponse(items=[], date=day or date(2026, 11, 29))

    async def add(self, follower_id, identifier, day=None):
        self.calls.append(("add", follower_id, identifier))
        return WatchlistResponse(items=[], date=date(2026, 11, 29))

    async def remove(self, follower_id, student_id, day=None):
        self.calls.append(("remove", follower_id, student_id))
        return WatchlistResponse(items=[], date=date(2026, 11, 29))


def client_for(role):
    service = FakeService()
    app = FastAPI()
    app.include_router(stats_router.router, prefix="/api/v1")
    account = SimpleNamespace(id=uuid4(), role=role)

    async def fake_account():
        return account

    async def fake_db():
        yield None

    async def no_csrf():
        return None

    app.dependency_overrides[get_current_account] = fake_account
    app.dependency_overrides[get_db_session] = fake_db
    app.dependency_overrides[require_same_origin] = no_csrf
    app.dependency_overrides[stats_router.get_watchlist_service] = lambda: service
    return TestClient(app, raise_server_exceptions=False), service, account


class Roles(unittest.TestCase):
    def test_secretary_general_and_super_admin_allowed(self):
        for role in ("secretary_general", "super_admin"):
            client, service, account = client_for(role)
            self.assertEqual(client.get("/api/v1/admin/sg/watchlist").status_code, 200)
            self.assertEqual(client.post("/api/v1/admin/sg/watchlist", json={"identifier": "240100000"}).status_code, 200)
            self.assertEqual(client.delete(f"/api/v1/admin/sg/watchlist/{uuid4()}").status_code, 200)
            self.assertTrue(all(c[1] == account.id for c in service.calls))

    def test_other_roles_get_403(self):
        for role in ("student", "finance", "transport_admin"):
            client, service, _ = client_for(role)
            self.assertEqual(client.get("/api/v1/admin/sg/watchlist").status_code, 403)
            self.assertEqual(client.post("/api/v1/admin/sg/watchlist", json={"identifier": "x"}).status_code, 403)
            self.assertEqual(client.delete(f"/api/v1/admin/sg/watchlist/{uuid4()}").status_code, 403)
            self.assertEqual(service.calls, [])


class DateRule(unittest.TestCase):
    def check(self, delta):
        with mock.patch.object(stats_service, "cairo_today", lambda: date(2026, 11, 29)):
            return stats_service.validate_date(date(2026, 11, 29) + timedelta(days=delta))

    def test_today_and_31_days_back_ok(self):
        self.assertEqual(self.check(0), date(2026, 11, 29))
        self.assertEqual(self.check(-31), date(2026, 10, 29))

    def test_future_and_32_days_back_rejected(self):
        for delta in (1, -32):
            with self.assertRaises(HTTPException) as ctx:
                self.check(delta)
            self.assertEqual((ctx.exception.status_code, ctx.exception.detail["code"]), (422, "DATE_INVALID"))


class ModelShape(unittest.TestCase):
    def test_limit_and_foreign_keys(self):
        self.assertEqual(WATCHLIST_LIMIT, 20)
        table = SgWatchEntry.__table__
        targets = {fk.target_fullname for fk in table.foreign_keys}
        self.assertEqual(targets, {"auth_accounts.id"})
        self.assertTrue(any(set(c.columns.keys()) == {"follower_id", "student_id"} for c in table.constraints
                            if c.__class__.__name__ == "UniqueConstraint"))


if __name__ == "__main__":
    unittest.main()
