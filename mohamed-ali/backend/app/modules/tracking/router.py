"""FastAPI routes for GPS ingestion and live bus tracking."""

import json
import uuid

from fastapi import APIRouter, Depends, Header, Request
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db_session
from app.modules.auth.dependencies import require_roles
from app.modules.auth.models import Account
from app.modules.operations import service as ops_service
from app.modules.operations.schemas import GPSIngestIn
from app.modules.tracking import service as tracking_service
from app.security.guardian import require_linked_child

router = APIRouter(tags=["tracking"])

rider_only = require_roles("student", "employee")
parent_only = require_roles("parent")


def get_lang(accept_language: str = Header(default="ar")) -> str:
    return "en" if accept_language.strip().lower().startswith("en") else "ar"


@router.post("/gps/ingest", operation_id="post_gps_ingest")
async def post_gps_ingest(
    request: Request,
    session: AsyncSession = Depends(get_db_session),
    device_id: str = Header(..., alias="X-Device-Id"),
    timestamp: str = Header(..., alias="X-Timestamp"),
    nonce: str = Header(..., alias="X-Nonce"),
    signature: str = Header(..., alias="X-Signature"),
):
    raw_body = await request.body()
    try:
        payload = GPSIngestIn.model_validate(json.loads(raw_body))
    except (json.JSONDecodeError, ValidationError) as exc:
        raise ops_service.err(422, "VALIDATION_ERROR", "Invalid GPS payload") from exc

    return await tracking_service.ingest_gps_fix(
        session,
        device_id=device_id,
        timestamp=timestamp,
        nonce=nonce,
        signature=signature,
        method=request.method,
        path=request.url.path,
        raw_body=raw_body,
        payload=payload,
    )


@router.get("/tracking/me")
async def get_my_tracking(
    session: AsyncSession = Depends(get_db_session),
    lang: str = Depends(get_lang),
    user: Account = Depends(rider_only),
):
    return await tracking_service.tracking_for_student(session, ops_service.as_uuid(user.id), lang)


@router.get("/parent/children/{student_id}/tracking")
async def get_parent_child_tracking(
    student_id: uuid.UUID,
    session: AsyncSession = Depends(get_db_session),
    lang: str = Depends(get_lang),
    user: Account = Depends(parent_only),
):
    await require_linked_child(session, user.id, student_id)
    return await tracking_service.tracking_for_student(session, student_id, lang)
