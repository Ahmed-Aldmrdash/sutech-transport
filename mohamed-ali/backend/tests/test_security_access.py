"""Access rules for GET /sos/{sos_id} and GET /admin/lines."""

import asyncio
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from app.modules.operations import router as ops_router
from app.modules.sos import service as sos_service

OWNER_ID = str(uuid.uuid4())


def _get_sos(monkeypatch, *, role: str, actor_id: str, rides: bool = False, crews: bool = False) -> dict:
    report = SimpleNamespace(raised_by_id=OWNER_ID, trip_id=str(uuid.uuid4()))
    monkeypatch.setattr(sos_service, "_load_report", AsyncMock(return_value=report))
    monkeypatch.setattr(sos_service, "_rides_today", AsyncMock(return_value=rides))
    monkeypatch.setattr(sos_service, "_crews_trip", AsyncMock(return_value=crews))
    monkeypatch.setattr(
        sos_service, "serialize_sos", lambda _: {"raised_by": {"id": OWNER_ID, "phone": "0100"}}
    )
    actor = SimpleNamespace(id=actor_id, role=role)
    return asyncio.run(sos_service.get_sos_for_actor(AsyncMock(), actor=actor, sos_id="x"))


@pytest.mark.parametrize("role", ["student", "employee", "driver", "supervisor"])
def test_sender_sees_own_sos(monkeypatch, role):
    assert _get_sos(monkeypatch, role=role, actor_id=OWNER_ID)["raised_by"]["phone"] == "0100"


def test_fellow_rider_sees_sos_without_phone(monkeypatch):
    data = _get_sos(monkeypatch, role="student", actor_id=str(uuid.uuid4()), rides=True)
    assert data["raised_by"]["phone"] == ""


@pytest.mark.parametrize("role", ["driver", "supervisor"])
def test_trip_crew_follows_a_rider_sos(monkeypatch, role):
    data = _get_sos(monkeypatch, role=role, actor_id=str(uuid.uuid4()), crews=True)
    assert data["raised_by"]["phone"] == "0100"


@pytest.mark.parametrize("role", ["student", "employee", "driver", "supervisor"])
def test_outsider_gets_404(monkeypatch, role):
    with pytest.raises(HTTPException) as exc:
        _get_sos(monkeypatch, role=role, actor_id=str(uuid.uuid4()))
    assert exc.value.status_code == 404


def test_parent_gets_403(monkeypatch):
    with pytest.raises(HTTPException) as exc:
        _get_sos(monkeypatch, role="parent", actor_id=str(uuid.uuid4()))
    assert exc.value.status_code == 403


def _guard(path: str, method: str):
    route = next(r for r in ops_router.router.routes if r.path == path and method in r.methods)
    return next(d.call for d in route.dependant.dependencies if d.name == "user")


def test_student_affairs_reads_lines_only():
    actor = SimpleNamespace(role="student_affairs")
    assert asyncio.run(_guard("/admin/lines", "GET")(account=actor)) is actor
    for path, method in (("/admin/lines", "POST"), ("/admin/lines/{line_id}", "GET")):
        with pytest.raises(HTTPException) as exc:
            asyncio.run(_guard(path, method)(account=actor))
        assert exc.value.status_code == 403
