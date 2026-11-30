"""Signed HTTP GPS ingestion; mount under the shared `/api/v1` prefix.

Devices authenticate with an HMAC signature, never with the browser session cookie, so this
route is excluded from `csrf_for_unsafe_methods` and has no role guard.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db_session
from app.modules.gps.models import GPSDevice
from app.modules.gps.schemas import GPSPoint
from app.modules.gps.service import GPSSink, derive_device_secret, get_gps_sink
from app.security.gps import GPSAuthError, verify_gps_request
from app.security.nonces import ReplayDetected, claim_gps_nonce

router = APIRouter(tags=["GPS"])


def _unauthorized() -> HTTPException:
    # One answer for every failure so callers cannot tell unknown devices from bad signatures.
    return HTTPException(
        status_code=401,
        detail={"code": "UNAUTHORIZED", "message": "Invalid device request"},
    )


@router.post("/gps/ingest", operation_id="gps.ingest", status_code=202)
async def ingest_gps(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    sink: Annotated[GPSSink, Depends(get_gps_sink)],
    device_id: Annotated[str | None, Header(alias="X-Device-Id")] = None,
    timestamp: Annotated[str | None, Header(alias="X-Timestamp")] = None,
    nonce: Annotated[str | None, Header(alias="X-Nonce")] = None,
    signature: Annotated[str | None, Header(alias="X-Signature")] = None,
) -> dict[str, bool]:
    if not (device_id and timestamp and nonce and signature):
        raise _unauthorized()
    body = await request.body()
    device = await session.scalar(
        select(GPSDevice).where(
            GPSDevice.device_id == device_id, GPSDevice.is_active.is_(True)
        )
    )
    try:
        if device is None:
            raise GPSAuthError("Unknown or disabled device")
        verify_gps_request(
            device_id=device.device_id,
            secret=derive_device_secret(device.device_id, device.key_version),
            method=request.method,
            path=request.url.path,
            timestamp=timestamp,
            nonce=nonce,
            signature=signature,
            body=body,
        )
    except GPSAuthError as exc:
        raise _unauthorized() from exc

    # Validate the (already authenticated) payload before claiming the nonce, so a malformed
    # update never burns it and the device can resend the corrected one.
    try:
        point = GPSPoint.model_validate_json(body)
    except ValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail={"code": "VALIDATION_ERROR", "message": "GPS payload is invalid"},
        ) from exc

    try:
        await claim_gps_nonce(session, device_id=device.device_id, nonce=nonce)
    except ReplayDetected as exc:
        await session.rollback()
        raise _unauthorized() from exc

    # The bus is taken from the device row, never from the request body.
    await sink.record(session, bus_id=device.bus_id, point=point)
    await session.commit()  # nonce claim and position are stored in one transaction
    return {"accepted": True}