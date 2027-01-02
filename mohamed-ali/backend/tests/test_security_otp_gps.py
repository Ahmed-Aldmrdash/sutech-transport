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
