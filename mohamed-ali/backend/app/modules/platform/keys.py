"""Keys the server generates for itself and keeps in the database, so no one has to paste a
secret into the host's settings: the Web Push (VAPID) key pair and the GPS master key."""
from __future__ import annotations

import base64
import hashlib
import hmac
import secrets

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.platform.models import AppSetting

_cache: dict[str, str] = {}


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


async def _get_or_create(session: AsyncSession, key: str, make) -> str:
    if key in _cache:
        return _cache[key]
    # Its own session, so making the key never commits the caller's half-done work.
    async with AsyncSession(bind=session.bind, expire_on_commit=False) as own:
        row = await own.get(AppSetting, key)
        if row is None:
            row = AppSetting(key=key, value=make())
            own.add(row)
            try:
                await own.commit()
            except IntegrityError:  # another worker made it first
                await own.rollback()
                row = await own.get(AppSetting, key)
        _cache[key] = row.value
    return _cache[key]


def _new_vapid_pem() -> str:
    private = ec.generate_private_key(ec.SECP256R1())
    return private.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                 serialization.NoEncryption()).decode("ascii")


async def vapid_private_pem(session: AsyncSession) -> str:
    return await _get_or_create(session, "vapid_private_pem", _new_vapid_pem)


async def vapid_public_key(session: AsyncSession) -> str:
    """The application server key browsers need, as base64url of the uncompressed point."""
    pem = await vapid_private_pem(session)
    private = serialization.load_pem_private_key(pem.encode("ascii"), password=None)
    public = private.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return _b64url(public)


async def gps_master_key(session: AsyncSession) -> bytes:
    value = await _get_or_create(session, "gps_master_key", lambda: _b64url(secrets.token_bytes(32)))
    return value.encode("ascii")


def derive_gps_secret(master: bytes, device_id: str, key_version: int) -> str:
    """43 url-safe characters; only the device and this server can compute it."""
    return _b64url(hmac.new(master, f"gps:{device_id}:{key_version}".encode(), hashlib.sha256).digest())
