import base64
import binascii
import json
import logging
import os
import uuid
from datetime import datetime, timedelta
from typing import Optional

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.subscriptions.common import (
    CARD_PREFIX,
    CARD_TTL,
    err,
    line_info,
    pick_lang,
    student_standing,
    user_basic,
    utcnow,
)
from app.modules.subscriptions.models import Subscription, SubscriptionStatus
from app.modules.subscriptions.service import active_subscription, expire_stale_holds, get_effective_line

log = logging.getLogger(__name__)
_card_key: Optional[Ed25519PrivateKey] = None


def _signing_key() -> Ed25519PrivateKey:
    global _card_key
    if _card_key is None:
        raw = os.getenv("CARD_ED25519_PRIVATE_KEY")
        if raw:
            _card_key = Ed25519PrivateKey.from_private_bytes(base64.b64decode(raw))
        else:
            log.warning("CARD_ED25519_PRIVATE_KEY not set - using ephemeral dev key")
            _card_key = Ed25519PrivateKey.generate()
    return _card_key


def _b64u(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _b64u_decode(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def issue_card_token(
    student_id: uuid.UUID, sub_id: uuid.UUID, line_id: uuid.UUID
) -> tuple[str, datetime]:
    now = utcnow()
    exp = now + CARD_TTL
    payload = json.dumps(
        {
            "v": 1,
            "sid": str(student_id),
            "sub": str(sub_id),
            "line": str(line_id),
            "iat": int(now.timestamp()),
            "exp": int(exp.timestamp()),
            "jti": uuid.uuid4().hex,
        },
        separators=(",", ":"),
    ).encode()
    sig = _signing_key().sign(payload)
    return f"{CARD_PREFIX}.{_b64u(payload)}.{_b64u(sig)}", exp


async def verify_card_token(session: AsyncSession, token: str) -> dict:
    """Async card verifier imported by Muhammad Nabil's /trips/{id}/scan endpoint."""
    try:
        prefix, p64, s64 = token.split(".")
        if prefix != CARD_PREFIX:
            raise ValueError
        payload = _b64u_decode(p64)
        _signing_key().public_key().verify(_b64u_decode(s64), payload)
        data = json.loads(payload)
        student_id = uuid.UUID(data["sid"])
        sub_id = uuid.UUID(data["sub"])
        exp = int(data["exp"])
    except (ValueError, KeyError, InvalidSignature, binascii.Error, json.JSONDecodeError):
        raise err(400, "CARD_INVALID")

    if utcnow().timestamp() > exp:
        raise err(400, "CARD_EXPIRED")

    sub = await session.get(Subscription, sub_id)
    if not sub or sub.student_id != student_id or sub.status != SubscriptionStatus.active:
        raise err(400, "CARD_INVALID")

    standing = await student_standing(session, student_id)
    if standing == "banned":
        raise err(409, "STUDENT_BANNED")
    if standing == "suspended":
        raise err(409, "STUDENT_SUSPENDED")

    eff = await get_effective_line(session, student_id)
    effective_line_id = eff[0] if eff else sub.line_id
    return {
        "student_id": student_id,
        "subscription_id": sub_id,
        "line_id": effective_line_id,
    }


async def my_card(session: AsyncSession, student_id: uuid.UUID, lang: str) -> dict:
    await expire_stale_holds(session)
    sub = await active_subscription(session, student_id)
    if not sub:
        raise err(403, "NOT_SUBSCRIBED")

    eff = await get_effective_line(session, student_id)
    line_id, stop_id = eff if eff else (sub.line_id, sub.stop_id)
    is_temp = (line_id != sub.line_id) or (stop_id != sub.stop_id)

    line = await line_info(session, line_id)
    stop_res = await session.execute(
        text("SELECT ar_name, en_name FROM stops WHERE id = :i"), {"i": stop_id}
    )
    stop = stop_res.first()
    token, exp = issue_card_token(student_id, sub.id, line_id)

    return {
        "student": {"student_id": str(student_id), **(await user_basic(session, student_id))},
        "line": {
            "id": str(line_id),
            "code": line.code if line else None,
            "name": pick_lang(lang, line.ar_name, line.en_name) if line else None,
        },
        "stop_name": pick_lang(lang, stop.ar_name, stop.en_name) if stop else None,
        "is_temporary_line": is_temp,
        "term": sub.term.name,
        "valid_until": sub.term.ends_on,
        "qr": {"token": token, "expires_at": exp},
    }
