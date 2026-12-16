"""Per-device key derivation and the integration boundary for storing positions."""

import hashlib
import hmac
import os
from typing import Protocol

from fastapi import HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.modules.gps.schemas import GPSPoint


def _master_key() -> bytes:
    configured = os.getenv("SUTECH_GPS_MASTER_KEY", "")
    if not configured:
        if settings.environment in {"development", "test"}:
            configured = "local-only-gps-master-key-change-before-deployment"
        else:
            raise HTTPException(
                status_code=503,
                detail={"code": "GPS_NOT_CONFIGURED", "message": "GPS ingestion is not configured"},
            )
    key = configured.encode("utf-8")
    if len(key) < 32:
        raise ValueError("SUTECH_GPS_MASTER_KEY must be at least 32 bytes")
    return key


def derive_device_secret(device_id: str, key_version: int) -> str:
    """Return the device's signing secret (64 hex chars) without ever storing it.

    Flash this value into the device once (see scripts/provision_gps_device.py). Rotating
    means increasing `GPSDevice.key_version` and re-flashing the device.
    """
    message = f"gps-device:{device_id}:{key_version}".encode("utf-8")
    return hmac.new(_master_key(), message, hashlib.sha256).hexdigest()


class GPSSink(Protocol):
    """Implemented by the tracking/operations module that stores positions."""

    async def record(self, session: AsyncSession, *, bus_id: str, point: GPSPoint) -> None: ...


def get_gps_sink(request: Request) -> GPSSink:
    """Return the storage adapter installed by the shared application."""
    sink = getattr(request.app.state, "gps_sink", None)
    if sink is None:
        raise HTTPException(
            status_code=503,
            detail={
                "code": "GPS_INTEGRATION_UNAVAILABLE",
                "message": "GPS storage is not connected yet",
            },
        )
    return sink