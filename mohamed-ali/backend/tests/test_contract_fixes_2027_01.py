"""Pure rules behind the January 2027 contract fixes (shapes the front end's zod schemas need)."""

import json
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

from app.modules.community import router as community
from app.modules.operations import service as ops
from app.modules.operations.models import CheckoutReason, EventRequestStatus, RiderState
from app.modules.subscriptions.router import RequestActor, _timeline_actor


def test_line_codes_sort_like_the_university_numbers():
    codes = ["10", "1-2", "14-2", "2", "1-1", "14-1", "23", "3"]
    assert sorted(codes, key=ops.line_code_key) == ["1-1", "1-2", "2", "3", "10", "14-1", "14-2", "23"]


def test_request_timeline_uses_the_contract_actors():
    assert _timeline_actor(RequestActor.student) == "student"
    assert _timeline_actor(RequestActor.finance) == "finance"
    assert _timeline_actor(RequestActor.hse) == "safety"
    assert _timeline_actor(RequestActor.registration) == "transport_office"


def test_checkout_reason_is_text_in_the_request_language():
    assert ops.checkout_reason_text("en", CheckoutReason.unwell) == "Felt unwell"
    assert ops.checkout_reason_text("ar", CheckoutReason.unwell) == "شعر بتعب"
    assert ops.checkout_reason_text("en", None) is None


def test_trip_record_has_a_line_object_and_a_stop_name():
    line = SimpleNamespace(id=uuid.uuid4(), code="7", ar_name="الشروق", en_name="El Shorouk")
    trip = SimpleNamespace(id=uuid.uuid4(), service_date=datetime(2027, 1, 3).date(),
                           direction=SimpleNamespace(value="outbound"))
    rider = SimpleNamespace(state=RiderState.boarded, boarded_at=None, arrived_at=None,
                            checked_out_at=None, checkout_reason=None)
    record = ops.trip_record("en", rider, trip, line, None)
    assert record["line"] == {"line_id": str(line.id), "code": "7", "name": "El Shorouk"}
    assert record["stop_name"] == ""
    assert record["outcome"] == "rode"


def test_event_registration_status():
    now = datetime(2027, 1, 3, 8, 0, tzinfo=timezone.utc)
    event = SimpleNamespace(status=EventRequestStatus.confirmed,
                            event_date=(now + timedelta(days=5)).date(),
                            departs_at=datetime(2027, 1, 1, 9, 0).time())
    win = SimpleNamespace(is_open=True, closes_at=now + timedelta(days=1), places=2)
    assert community._registration_status(event, win, 1, now) == "open"
    assert community._registration_status(event, win, 2, now) == "full"
    win.is_open = False
    assert community._registration_status(event, win, 0, now) == "closed"
    win.is_open = True
    event.status = EventRequestStatus.cancelled
    assert community._registration_status(event, win, 0, now) == "closed"


def test_event_times_are_hh_mm():
    assert community._hhmm(datetime(2027, 1, 1, 7, 30, 15).time()) == "07:30"
    assert community._hhmm(None) is None


def test_users_page_lists_office_roles_only():
    for role in ("driver", "supervisor", "employee", "student", "parent"):
        assert role not in community.OFFICE_ROLES


def test_seed_routes_are_the_real_lines():
    data = json.loads((Path(__file__).parents[1] / "scripts" / "data" / "lines_and_stops.json").read_text(encoding="utf-8"))
    codes = [line["code"] for line in data["lines"]]
    assert len(codes) == 25 and len(set(codes)) == 25
    assert sum(len(line["stops"]) for line in data["lines"]) == 171
    assert all(len(line["plate"]) > 0 and line["driver"]["phone"].startswith("010") for line in data["lines"])
