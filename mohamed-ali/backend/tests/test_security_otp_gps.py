"""OTP guess counter and per-device GPS keys."""

import asyncio
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.modules.auth import service as auth_service
from app.modules.tracking import service as tracking_service


def _request_again(monkeypatch, *, sent_ago: timedelta) -> int:
    account = SimpleNamespace(id="a1", is_active=True, phone="01000000000", name="Test", name_ar=None)
    challenge = SimpleNamespace(
        locked_until=None,
        sent_at=auth_service.utcnow() - sent_ago,
        attempts_left=1,
        code_hash="",
        expires_at=None,
    )
    session = AsyncMock()
    session.add = MagicMock()
    session.scalar.side_effect = [account, challenge]
    monkeypatch.setattr(auth_service, "deliver_otp", AsyncMock(return_value=None))
    result = asyncio.run(auth_service.request_otp(session, "240100101"))
    return result["attempts_left"]


def test_resend_keeps_wrong_guess_count(monkeypatch):
    assert _request_again(monkeypatch, sent_ago=timedelta(seconds=61)) == 1


def test_counter_resets_after_quiet_period(monkeypatch):
    assert _request_again(monkeypatch, sent_ago=timedelta(minutes=16)) == 3


@pytest.mark.parametrize("configured", ["{}", '{"bus-1": "x"}'])
def test_unknown_gps_device_has_no_fallback_key(monkeypatch, configured):
    monkeypatch.setenv("SUTECH_GPS_DEVICE_SECRETS", configured)
    monkeypatch.setenv("SUTECH_GPS_DEFAULT_SECRET", "shared-secret-that-must-be-ignored-000")
    assert tracking_service.get_gps_device_secret("bus-2") is None


def test_production_sends_no_demo_code_without_sms(monkeypatch):
    monkeypatch.setattr(auth_service.settings, "environment", "production")
    monkeypatch.setattr(auth_service.settings, "demo_login", False)
    monkeypatch.delenv("SUTECH_SMS_GATEWAY_URL", raising=False)
    with pytest.raises(auth_service.HTTPException) as caught:
        asyncio.run(auth_service.deliver_otp("01000000000", "123456"))
    assert caught.value.detail["code"] == "SMS_NOT_CONFIGURED"


def test_demo_login_test_deployment_returns_the_code(monkeypatch):
    monkeypatch.setattr(auth_service.settings, "environment", "production")
    monkeypatch.setattr(auth_service.settings, "demo_login", True)
    assert asyncio.run(auth_service.deliver_otp("01000000000", "123456")) == "123456"


def test_card_key_accepts_base64_or_any_secret():
    import base64 as b64

    from app.modules.subscriptions.router import _card_seed

    raw = bytes(range(32))
    assert _card_seed(b64.b64encode(raw).decode()) == raw
    assert len(_card_seed("host-generated-random-value")) == 32
    assert _card_seed("same") == _card_seed("same")


def test_otp_goes_to_mapped_email_through_brevo(monkeypatch):
    sent = {}

    async def fake_post(api_key, sender, to, code):
        sent.update(api_key=api_key, sender=sender, to=to, code=code)

    monkeypatch.setenv("BREVO_API_KEY", "test-key")
    monkeypatch.setenv("SUTECH_OTP_EMAIL_FROM", "team@example.com")
    monkeypatch.setenv("SUTECH_OTP_EMAILS", '{"ADM-1001": "ahmed@example.edu"}')
    monkeypatch.setattr(auth_service, "_post_brevo_email", fake_post)
    email = auth_service.otp_email_for(auth_service.normalize_identifier("ADM-1001"))
    assert email == "ahmed@example.edu"
    assert auth_service.otp_email_for("240100101") is None
    assert asyncio.run(auth_service.deliver_otp("01000000000", "1234", email)) is None
    assert sent == {"api_key": "test-key", "sender": "team@example.com", "to": "ahmed@example.edu", "code": "1234"}
    assert auth_service.mask_email("ahmed@example.edu") == "ah\u2022\u2022\u2022@example.edu"


def test_otp_email_off_without_brevo_settings(monkeypatch):
    monkeypatch.delenv("BREVO_API_KEY", raising=False)
    monkeypatch.setenv("SUTECH_OTP_EMAILS", '{"ADM-1001": "ahmed@example.edu"}')
    assert auth_service.otp_email_for("adm-1001") is None
    monkeypatch.setenv("BREVO_API_KEY", "k")
    monkeypatch.setenv("SUTECH_OTP_EMAIL_FROM", "team@example.com")
    monkeypatch.setenv("SUTECH_OTP_EMAILS", "not json")
    assert auth_service.otp_email_for("adm-1001") is None


def test_otp_response_omits_null_demo_code():
    """The front end's schema takes demo_code as a string or absent, never null."""
    from app.modules.auth.router import router

    route = next(r for r in router.routes if getattr(r, "path", "").endswith("/otp"))
    assert route.response_model_exclude_none is True


def test_uploads_are_kept_in_the_database(tmp_path, monkeypatch):
    """Railway wipes the disk on redeploy: the file endpoint must fall back to the database copy."""
    from unittest.mock import MagicMock
    from app.modules.subscriptions import router as subs

    monkeypatch.setattr(subs, "UPLOAD_DIR", str(tmp_path))
    session = MagicMock()
    key = subs.store_file(session, b"\x89PNG-data", "image/png")
    stored = session.add.call_args.args[0]
    assert isinstance(stored, subs.StoredFile)
    assert (stored.storage_key, stored.content_type, stored.data) == (key, "image/png", b"\x89PNG-data")
    assert (tmp_path / key).read_bytes() == b"\x89PNG-data"


def test_otp_goes_to_every_mapped_email_one_by_one(monkeypatch):
    sent = []

    async def fake_post(api_key, sender, to, code):
        if to == "down@example.edu":
            raise OSError("mailbox down")
        sent.append(to)

    monkeypatch.setenv("BREVO_API_KEY", "test-key")
    monkeypatch.setenv("SUTECH_OTP_EMAIL_FROM", "team@example.com")
    monkeypatch.setenv("SUTECH_OTP_EMAILS", '{"250102519": ["abanoub@example.edu", "down@example.edu", "ahmed@example.edu"], "FIN-1001": "ahmed@example.edu, omar@example.edu"}')
    monkeypatch.setattr(auth_service, "_post_brevo_email", fake_post)
    email = auth_service.otp_email_for("250102519")
    assert auth_service.mask_email(email) == "ab\u2022\u2022\u2022@example.edu"
    assert asyncio.run(auth_service.deliver_otp("01000000000", "1234", email)) is None
    assert sent == ["abanoub@example.edu", "ahmed@example.edu"]
    assert auth_service.otp_email_for(auth_service.normalize_identifier("FIN-1001")) == "ahmed@example.edu,omar@example.edu"


def test_audit_actions_use_the_names_the_activity_page_knows():
    from app.modules.reports.service import frontend_audit_action

    assert frontend_audit_action("user_created") == "user_added"
    assert frontend_audit_action("discipline_created", "ban") == "student_banned"
    assert frontend_audit_action("user_updated", "role=finance; active=False") == "user_stopped"
    assert frontend_audit_action("announcement_published") == "announcement_posted"
    assert frontend_audit_action("export_report_pdf") is None
    assert frontend_audit_action("payment_approved") == "payment_approved"


def _resolve_complaint(monkeypatch, action_taken):
    import asyncio
    import types
    import uuid

    import app.modules.subscriptions.router as subs

    student, guardian = uuid.uuid4(), uuid.uuid4()
    r = types.SimpleNamespace(
        id=uuid.uuid4(), kind=subs.RequestKind.complaint, status=subs.RequestStatus.in_review,
        student_id=student, reference="R-1", action_taken=False, events=[],
    )
    added = []

    class FakeSession:
        def add(self, obj):
            added.append(obj)

        async def commit(self):
            pass

    async def fake_office_request(*a, **k):
        return r

    async def fake_guardian(_s, sid):
        return guardian if sid == student else None

    async def noop(*a, **k):
        return None

    monkeypatch.setattr(subs, "_office_request", fake_office_request)
    monkeypatch.setattr(subs, "_allowed_actions", lambda _r: ["resolve"])
    monkeypatch.setattr(subs, "guardian_user_for", fake_guardian)
    monkeypatch.setattr(subs, "_add_event", lambda *a, **k: None)
    monkeypatch.setattr(subs, "record_audit", noop)
    monkeypatch.setattr(subs, "emit_event", noop)
    monkeypatch.setattr(subs, "admin_get_request", noop)
    user = types.SimpleNamespace(id=uuid.uuid4(), role="transport_admin")
    body = subs.RequestActionIn(action="resolve", note="We spoke to the driver.", refund_piasters=None, action_taken=action_taken)
    asyncio.run(subs.admin_act_on_request(FakeSession(), user, r.id, body, "ar"))
    return r, guardian, added


def test_complaint_can_be_closed_without_ticking_action_taken(monkeypatch):
    r, _guardian, added = _resolve_complaint(monkeypatch, False)
    assert r.action_taken is False
    # The student hears the answer; the guardian hears nothing without "we took action".
    assert [n.kind for n in added] == ["request_update"]


def test_complaint_action_taken_tells_the_guardian(monkeypatch):
    r, guardian, added = _resolve_complaint(monkeypatch, True)
    assert r.action_taken is True
    [note] = [n for n in added if n.kind == "complaint_action"]
    assert note.account_id == guardian and note.kind == "complaint_action"
    assert note.body == "We spoke to the driver."
