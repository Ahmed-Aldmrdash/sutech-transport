"""Shared helpers for the integration tests.

Run them from a temporary folder where this backend is overlaid on the shared one
(Mohamed's `app.db`, `app.core`, `app.common`), using SQLite.
"""

import os

# Must be set before any `app.*` import creates the settings object and the DB engine.
os.environ.setdefault("SUTECH_ENVIRONMENT", "test")
os.environ.setdefault("SUTECH_DATABASE_URL", "sqlite+aiosqlite:///./flow_test.db")

import unittest  # noqa: E402
from datetime import UTC, datetime  # noqa: E402

import httpx  # noqa: E402
from fastapi import Depends, FastAPI  # noqa: E402
from fastapi.exceptions import RequestValidationError  # noqa: E402
from starlette.exceptions import HTTPException as StarletteHTTPException  # noqa: E402

from app.common.errors import (  # noqa: E402
    http_exception_handler,
    validation_exception_handler,
)
from app.db.base import Base  # noqa: E402
from app.db.session import SessionFactory, engine  # noqa: E402
from app.modules.auth import models as _auth_models  # noqa: E402,F401 - register tables
from app.modules.auth.dependencies import csrf_for_unsafe_methods  # noqa: E402
from app.modules.auth.models import Account  # noqa: E402
from app.modules.auth.router import profile_router, router as auth_router  # noqa: E402
from app.modules.auth.service import normalize_identifier  # noqa: E402
from app.modules.gps import models as _gps_models  # noqa: E402,F401 - register tables
from app.modules.gps.router import router as gps_router  # noqa: E402
from app.modules.sos import models as _sos_models  # noqa: E402,F401 - register tables
from app.modules.sos.gateway import GPSFix, TripSOSContext  # noqa: E402
from app.modules.sos.router import router as sos_router  # noqa: E402
from app.security import nonces as _nonces  # noqa: E402,F401 - register tables

ORIGIN = {"Origin": "http://localhost:3000"}
BASE_URL = "http://127.0.0.1:8000"

# identifier, role, phone, is_active
ACCOUNTS = [
    ("240100101", "student", "01000000001", True),
    ("DRV-1001", "driver", "01000000002", True),
    ("DRV-1002", "driver", "01000000003", True),
    ("SUP-1001", "supervisor", "01000000004", True),
    ("ADM-TRN", "transport_admin", "01000000005", True),
    ("ADM-SUP", "super_admin", "01000000006", True),
    ("CLN-1001", "clinic", "01000000007", True),
    ("240100000", "student", "01000000008", False),
]


class FakeSOSGateway:
    """Stands in for the operations module: trusted trip, GPS and rider data."""

    LAT, LNG = 30.1234, 31.5678

    async def trip_for_crew(self, session, *, trip_id, actor):
        if trip_id not in {"trip_1", "trip_ended"}:
            return None
        return TripSOSContext(
            trip_id=trip_id,
            line_id="line_7",
            bus_id="bus_3",
            direction="outbound",
            status="ended" if trip_id == "trip_ended" else "in_progress",
            gps_fix=GPSFix(self.LAT, self.LNG, datetime.now(UTC)),
            riders_on_board=12,
        )

    async def admin_details(self, session, *, report):
        return {
            "line": {"line_id": "line_7", "code": "L7", "name": "Line 7"},
            "direction": "outbound",
            "bus": {"bus_id": "bus_3", "bus_type": "minibus", "plate": "ABC 123", "seats": 14},
            "driver": {"driver_id": "drv_1", "name": "Kamal", "phone": "01000000002"},
            "raised_by_phone": report.raised_by_phone,
            "replacements": [],
            "campus_location": {"lat": 29.3, "lng": 30.8},
        }


class RecordingGPSSink:
    """Stands in for the tracking module that stores positions."""

    def __init__(self) -> None:
        self.records: list[tuple[str, object]] = []

    async def record(self, session, *, bus_id, point) -> None:
        self.records.append((bus_id, point))


def build_app() -> FastAPI:
    """A minimal app wired like the shared one will be (app-wide CSRF guard included)."""
    app = FastAPI(dependencies=[Depends(csrf_for_unsafe_methods)])
    app.add_exception_handler(StarletteHTTPException, http_exception_handler)
    app.add_exception_handler(RequestValidationError, validation_exception_handler)
    for router in (auth_router, profile_router, sos_router, gps_router):
        app.include_router(router, prefix="/api/v1")
    app.state.sos_gateway = FakeSOSGateway()
    app.state.gps_sink = RecordingGPSSink()
    return app


class FlowCase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.drop_all)
            await connection.run_sync(Base.metadata.create_all)
        async with SessionFactory() as session:
            for identifier, role, phone, active in ACCOUNTS:
                session.add(
                    Account(
                        identifier=identifier,
                        identifier_key=normalize_identifier(identifier),
                        phone=phone,
                        name=f"User {identifier}",
                        role=role,
                        is_active=active,
                    )
                )
            await session.commit()
        self.app = build_app()
        self.transport = httpx.ASGITransport(app=self.app)

    async def asyncTearDown(self) -> None:
        await engine.dispose()

    def client(self) -> httpx.AsyncClient:
        client = httpx.AsyncClient(transport=self.transport, base_url=BASE_URL)
        self.addAsyncCleanup(client.aclose)
        return client

    async def request_code(self, client: httpx.AsyncClient, identifier: str) -> str:
        response = await client.post(
            "/api/v1/auth/otp", json={"identifier": identifier}, headers=ORIGIN
        )
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["demo_code"]

    async def sign_in(self, identifier: str) -> httpx.AsyncClient:
        client = self.client()
        code = await self.request_code(client, identifier)
        response = await client.post(
            "/api/v1/auth/login",
            json={"identifier": identifier, "code": code},
            headers=ORIGIN,
        )
        self.assertEqual(response.status_code, 200, response.text)
        return client