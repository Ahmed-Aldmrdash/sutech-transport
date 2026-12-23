"""Reports router uses the shared auth dependency (no local JWT). Fakes only: no DB, no real session."""
import unittest
from types import SimpleNamespace
from uuid import uuid4

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from app.db.session import get_db_session
from app.modules.auth.dependencies import get_current_account
from app.modules.reports import router as reports_router


class FakeService:
    def __init__(self):
        self.catalog_roles = []

    def get_catalog_for_role(self, *, role, lang="ar"):
        self.catalog_roles.append(role)
        return {"items": []}

    async def list_audit_logs(self, *, actor_role, params):
        self.catalog_roles.append("audit:" + actor_role)
        return {"items": [], "total": 0, "page": params.page, "page_size": params.page_size}


def build_app(account=None, auth_error=None):
    service = FakeService()
    app = FastAPI()
    app.include_router(reports_router.router, prefix="/api/v1")

    async def fake_account():
        if auth_error:
            raise auth_error
        return account

    async def fake_db():
        yield None

    app.dependency_overrides[get_current_account] = fake_account
    app.dependency_overrides[get_db_session] = fake_db
    app.dependency_overrides[reports_router.get_reports_service] = lambda: service
    return TestClient(app, raise_server_exceptions=False), service


class ReportsSharedAuthTests(unittest.TestCase):
    def test_no_local_jwt_left_in_router(self):
        self.assertFalse(hasattr(reports_router, "jwt"))

    def test_catalog_uses_role_from_shared_account(self):
        account = SimpleNamespace(id=uuid4(), role="finance")
        client, service = build_app(account=account)
        response = client.get("/api/v1/admin/reports")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(service.catalog_roles, ["finance"])

    def test_shared_auth_401_is_passed_through(self):
        error = HTTPException(status_code=401, detail={"code": "UNAUTHORIZED", "message": "Sign-in required"})
        client, service = build_app(auth_error=error)
        response = client.get("/api/v1/admin/reports")
        self.assertEqual(response.status_code, 401)
        self.assertEqual(service.catalog_roles, [])

    def test_bearer_header_no_longer_authenticates(self):
        error = HTTPException(status_code=401, detail={"code": "UNAUTHORIZED", "message": "Sign-in required"})
        client, _ = build_app(auth_error=error)
        response = client.get("/api/v1/admin/reports", headers={"Authorization": "Bearer anything"})
        self.assertEqual(response.status_code, 401)

    def test_role_outside_policy_gets_403_forbidden_json(self):
        account = SimpleNamespace(id=uuid4(), role="student")
        client, service = build_app(account=account)
        response = client.get("/api/v1/admin/reports")
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["detail"]["code"], "FORBIDDEN")
        self.assertEqual(service.catalog_roles, [])

    def test_audit_is_super_admin_only(self):
        finance, service = build_app(account=SimpleNamespace(id=uuid4(), role="finance"))
        self.assertEqual(finance.get("/api/v1/admin/audit").status_code, 403)
        self.assertEqual(service.catalog_roles, [])
        admin, service = build_app(account=SimpleNamespace(id=uuid4(), role="super_admin"))
        self.assertEqual(admin.get("/api/v1/admin/audit").status_code, 200)
        self.assertEqual(service.catalog_roles, ["audit:super_admin"])


if __name__ == "__main__":
    unittest.main()
