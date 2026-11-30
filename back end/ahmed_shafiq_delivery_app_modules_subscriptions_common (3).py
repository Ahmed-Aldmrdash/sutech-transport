import base64
import binascii
import enum
import logging
import os
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, Optional
from zoneinfo import ZoneInfo

from fastapi import Depends, Header, HTTPException
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, Field
from sqlalchemy import Enum, ForeignKey, String, UniqueConstraint, func, select, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.session import get_db_session

log = logging.getLogger(__name__)

CAIRO = ZoneInfo("Africa/Cairo")
UTC = timezone.utc

HOLD_DURATION = timedelta(hours=24)
LIVE_SUB_STATUSES = ("reserved", "review_payment", "active")
OPEN_REQUEST_STATUSES = ("guardian_awaiting", "submitted", "in_review")
MAX_FILE_BYTES = 5 * 1024 * 1024
ALLOWED_RECEIPT_TYPES = {"image/jpeg", "image/png", "application/pdf"}
ALLOWED_PHOTO_TYPES = {"image/jpeg", "image/png", "image/webp"}
MAX_ATTACHMENTS = 3
CARD_TTL = timedelta(seconds=30)
CARD_PREFIX = "SUT1"
GUARDIAN_CHANGE_WINDOW = timedelta(minutes=10)
PAYOUT_DAYS = 45
PROCESSING_DAYS = 3
UPLOAD_DIR = os.getenv("UPLOAD_DIR", "./uploads")

REFUND_SCHEDULE = [
    {"from": date(2026, 9, 20), "to": date(2026, 10, 8), "deduction_percent": 25},
    {"from": date(2026, 10, 9), "to": date(2026, 10, 29), "deduction_percent": 50},
    {"from": date(2026, 10, 30), "to": None, "deduction_percent": 100},
]

DEFAULT_PAYMENT_INSTRUCTIONS = {
    "bank_name": "البنك الأهلي المصري",
    "account_name": None,
    "account_number": None,
    "iban": None,
    "swift_code": None,
    "currency": "EGP",
    "hours_office": None,
    "room_cashier": "045A",
    "room_transport": "039A",
}

def utcnow() -> datetime:
    return datetime.now(UTC)

def cairo_today() -> date:
    return datetime.now(CAIRO).date()

def err(status: int, code: str, message: str = "") -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "message": message or code})

def pg_enum(py_enum: type[enum.Enum], name: str) -> Enum:
    return Enum(py_enum, name=name, values_callable=lambda e: [m.value for m in e])

def pick_lang(lang: str, ar: Optional[str], en: Optional[str]) -> Optional[str]:
    return (en or ar) if lang == "en" else (ar or en)

# -------------------------------------------------------------------------
# Auth Dependency Integration (Mahmoud's module with safe fallback)
# -------------------------------------------------------------------------
@dataclass
class CurrentUser:
    id: uuid.UUID
    role: str
    name: str = ""

try:
    from app.modules.auth.dependencies import get_current_user  # type: ignore
except ImportError:
    async def get_current_user() -> CurrentUser:  # type: ignore
        raise err(401, "UNAUTHORIZED", "Auth session missing or invalid")

def require_roles(*roles: str) -> Callable:
    async def dep(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
        if user.role not in roles:
            raise err(403, "FORBIDDEN", "Not allowed for this role")
        return user
    return dep

def get_lang(accept_language: str = Header(default="ar")) -> str:
    return "en" if accept_language.strip().lower().startswith("en") else "ar"

def idempotency_key(
    idempotency_key_header: Optional[str] = Header(default=None, alias="Idempotency-Key")
) -> Optional[str]:
    return idempotency_key_header

# -------------------------------------------------------------------------
# Idempotency Model & Async Helper
# -------------------------------------------------------------------------
class SubsIdempotencyKey(Base):
    __tablename__ = "subs_idempotency_keys"
    __table_args__ = (
        UniqueConstraint("user_id", "key", "endpoint", name="uq_subs_idem_user_key_endpoint"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    key: Mapped[str] = mapped_column(String(100), nullable=False)
    endpoint: Mapped[str] = mapped_column(String(120), nullable=False)
    response_body: Mapped[dict] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

async def run_idempotent(
    session: AsyncSession,
    user_id: uuid.UUID,
    key: Optional[str],
    endpoint: str,
    fn: Callable[[], Any],
) -> Any:
    if not key:
        return await fn()
    q = select(SubsIdempotencyKey).where(
        SubsIdempotencyKey.user_id == user_id,
        SubsIdempotencyKey.key == key,
        SubsIdempotencyKey.endpoint == endpoint,
    )
    found = await session.scalar(q)
    if found:
        return found.response_body

    result = jsonable_encoder(await fn())
    try:
        session.add(
            SubsIdempotencyKey(
                user_id=user_id,
                key=key,
                endpoint=endpoint,
                response_body=result,
            )
        )
        await session.commit()
    except IntegrityError:
        await session.rollback()
        found = await session.scalar(q)
        if found:
            return found.response_body
    return result

# -------------------------------------------------------------------------
# Audit & Event Helpers (Async)
# -------------------------------------------------------------------------
async def emit_event(session: AsyncSession, event_type: str, payload: dict) -> None:
    log.info("event %s %s", event_type, payload)

async def record_audit(
    session: AsyncSession,
    actor_id: uuid.UUID,
    action: str,
    area: str,
    target: str,
    detail: str = "",
) -> None:
    try:
        from app.common.audit import write_audit  # type: ignore
        res = write_audit(session, actor_id=actor_id, action=action, area=area, target=target, detail=detail)
        if hasattr(res, "__await__"):
            await res
    except ImportError:
        log.info("audit actor=%s action=%s area=%s target=%s detail=%s", actor_id, action, area, target, detail)

# -------------------------------------------------------------------------
# File Validation & Storage (Base64 <= 5MB + Magic Bytes Check)
# -------------------------------------------------------------------------
class FileUploadIn(BaseModel):
    file_name: str = Field(max_length=255)
    content_type: str
    data_base64: str

MAGIC_SIGNATURES = {
    "image/jpeg": [b"\xff\xd8\xff"],
    "image/png": [b"\x89PNG\r\n\x1a\n"],
    "image/webp": [b"RIFF"],
    "application/pdf": [b"%PDF-"],
}

def decode_file(f: FileUploadIn, allowed: set[str]) -> bytes:
    if f.content_type not in allowed:
        raise err(422, "FILE_TYPE", "Unsupported file content type")
    try:
        data = base64.b64decode(f.data_base64, validate=True)
    except (binascii.Error, ValueError):
        raise err(422, "VALIDATION_ERROR", "File is not valid base64")
    if len(data) > MAX_FILE_BYTES:
        raise err(413, "RECEIPT_TOO_LARGE", "File exceeds 5MB limit")
    sigs = MAGIC_SIGNATURES.get(f.content_type, [])
    if sigs and not any(data.startswith(s) for s in sigs):
        raise err(422, "FILE_TYPE", "File binary signature does not match content_type")
    if f.content_type == "image/webp" and data[8:12] != b"WEBP":
        raise err(422, "FILE_TYPE", "Invalid WEBP header")
    return data

def store_file(data: bytes) -> str:
    key = uuid.uuid4().hex
    os.makedirs(UPLOAD_DIR, exist_ok=True)
    with open(os.path.join(UPLOAD_DIR, key), "wb") as fh:
        fh.write(data)
    return key

def file_url(storage_key: Optional[str]) -> Optional[str]:
    return f"/api/v1/files/{storage_key}" if storage_key else None

# -------------------------------------------------------------------------
# Cross-Module Async Queries (Nabil's Lines/Stops & Mahmoud's Users/Guardians)
# -------------------------------------------------------------------------
async def line_info(session: AsyncSession, line_id: uuid.UUID, lock: bool = False):
    """Reads seat capacity & pricing directly from Nabil's `lines` table."""
    sql = "SELECT id, code, ar_name, en_name, price_piasters, total_seats, is_active FROM lines WHERE id = :i"
    if lock:
        sql += " FOR UPDATE"
    res = await session.execute(text(sql), {"i": line_id})
    return res.first()

async def stop_info(session: AsyncSession, stop_id: uuid.UUID, line_id: uuid.UUID):
    res = await session.execute(
        text("SELECT id, ar_name, en_name FROM stops WHERE id = :s AND line_id = :l"),
        {"s": stop_id, "l": line_id},
    )
    return res.first()

async def stop_by_id(session: AsyncSession, stop_id: uuid.UUID):
    res = await session.execute(
        text("SELECT id, ar_name, en_name FROM stops WHERE id = :i"),
        {"i": stop_id},
    )
    return res.first()

async def user_basic(session: AsyncSession, user_id: uuid.UUID) -> dict:
    res = await session.execute(
        text("SELECT id, name, identifier, phone FROM users WHERE id = :i"),
        {"i": user_id},
    )
    row = res.first()
    return (
        {"name": row.name, "identifier": row.identifier, "phone": row.phone}
        if row
        else {"name": "", "identifier": "", "phone": None}
    )

async def user_by_identifier(session: AsyncSession, identifier: str) -> Optional[uuid.UUID]:
    return await session.scalar(
        text("SELECT id FROM users WHERE identifier = :i LIMIT 1"),
        {"i": identifier.strip()},
    )

async def student_ids_matching(session: AsyncSession, q: str) -> list[uuid.UUID]:
    res = await session.execute(
        text("SELECT id FROM users WHERE identifier ILIKE :q OR name ILIKE :q"),
        {"q": f"%{q}%"},
    )
    return [r.id for r in res.all()]

async def guardian_user_for(session: AsyncSession, student_id: uuid.UUID) -> Optional[uuid.UUID]:
    return await session.scalar(
        text("SELECT guardian_user_id FROM guardians WHERE student_id = :s LIMIT 1"),
        {"s": student_id},
    )

async def guardian_children_rows(session: AsyncSession, guardian_id: uuid.UUID):
    res = await session.execute(
        text(
            "SELECT u.id, u.name, u.identifier, u.phone "
            "FROM guardians g JOIN users u ON u.id = g.student_id "
            "WHERE g.guardian_user_id = :g ORDER BY u.name ASC"
        ),
        {"g": guardian_id},
    )
    return res.all()

async def student_standing(session: AsyncSession, student_id: uuid.UUID) -> str:
    """Checks discipline standing (good / warned / suspended / banned) if discipline table exists."""
    try:
        res = await session.execute(
            text(
                "SELECT action FROM discipline_records "
                "WHERE student_id = :s AND lifted_at IS NULL "
                "AND (ends_on IS NULL OR ends_on >= CURRENT_DATE)"
            ),
            {"s": student_id},
        )
        actions = {r.action for r in res.all()}
        if "ban" in actions:
            return "banned"
        if "suspension" in actions:
            return "suspended"
        if "warning" in actions:
            return "warned"
    except Exception:
        pass
    return "good"
