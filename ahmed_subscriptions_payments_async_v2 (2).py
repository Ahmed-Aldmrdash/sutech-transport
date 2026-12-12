"""
==============================================================================
Ahmed Shafiq's Backend Module (ASYNC) -> subscriptions, payments, card, requests
SUtech Transportation System (FastAPI + SQLAlchemy 2 Async + PostgreSQL)
==============================================================================
"""
from __future__ import annotations

import base64
import binascii
import enum
import json
import logging
import os
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any, Awaitable, Callable, Optional
from zoneinfo import ZoneInfo

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi import APIRouter, Depends, Header, HTTPException, Query
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, Field
from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    Sequence,
    String,
    Text,
    UniqueConstraint,
    func,
    or_,
    select,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column, relationship, selectinload

from app.db.base import Base
from app.db.session import get_db_session

log = logging.getLogger(__name__)

# =============================================================================
# 1. Constants & Helpers
# =============================================================================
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
PAYOUT_DAYS, PROCESSING_DAYS = 45, 3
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
    "room_cashier": "A045",
    "room_transport": "A039",
    "max_file_mb": 5,
}

REQUEST_TITLES = {
    "change_line": ("طلب تغيير خط السير", "Line change request"),
    "refund": ("طلب استرداد", "Refund request"),
    "complaint": ("شكوى", "Complaint"),
    "model_permit": ("تصريح إدخال مجسم", "Model permit request"),
}


def utcnow() -> datetime:
    return datetime.now(UTC)


def cairo_today() -> date:
    return datetime.now(CAIRO).date()


def err(status: int, code: str, message: str = "") -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "message": message or code})


def pg_enum(py_enum: type[enum.Enum], name: str) -> Enum:
    return Enum(py_enum, name=name, values_callable=lambda e: [m.value for m in e])


def emit_event(event_type: str, payload: dict[str, Any]) -> None:
    """Hook for Notifications / WebSocket dispatch."""
    log.info("event %s %s", event_type, payload)


async def record_audit(
    session: AsyncSession,
    actor_id: uuid.UUID,
    action: str,
    area: str,
    target: str,
    detail: str = "",
) -> None:
    """Writes to shared audit log within the same transaction when available."""
    try:
        from app.common.audit import write_audit  # type: ignore

        res = write_audit(session, actor_id=actor_id, action=action, area=area, target=target, detail=detail)
        if hasattr(res, "__await__"):
            await res
    except ImportError:
        log.info("audit %s %s %s %s", action, area, target, detail)


# =============================================================================
# 2. Models
# =============================================================================
class SubscriptionStatus(str, enum.Enum):
    reserved = "reserved"
    review_payment = "review_payment"
    active = "active"
    expired = "expired"
    cancelled = "cancelled"


class PaymentMethod(str, enum.Enum):
    bank_deposit = "bank_deposit"
    bank_transfer = "bank_transfer"
    card_at_office = "card_at_office"


class PaymentStatus(str, enum.Enum):
    pending_review = "pending_review"
    approved = "approved"
    rejected = "rejected"


class RequestKind(str, enum.Enum):
    change_line = "change_line"
    refund = "refund"
    complaint = "complaint"
    model_permit = "model_permit"


class RequestStatus(str, enum.Enum):
    guardian_awaiting = "guardian_awaiting"
    submitted = "submitted"
    in_review = "in_review"
    approved = "approved"
    rejected = "rejected"
    resolved = "resolved"
    withdrawn = "withdrawn"


class RequestActor(str, enum.Enum):
    student = "student"
    guardian = "guardian"
    transport_office = "transport_office"
    finance = "finance"


class LineChangeDuration(str, enum.Enum):
    temporary = "temporary"
    permanent = "permanent"


class RefundReason(str, enum.Enum):
    standard = "standard"
    medical = "medical"
    bereavement = "bereavement"
    transfer = "transfer"


class ComplaintCategory(str, enum.Enum):
    driver_behaviour = "driver_behaviour"
    delay = "delay"
    bus_condition = "bus_condition"
    crowding = "crowding"
    safety = "safety"
    payment = "payment"
    other = "other"


class GuardianDecision(str, enum.Enum):
    approved = "approved"
    refused = "refused"


class Term(Base):
    __tablename__ = "terms"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    starts_on: Mapped[date] = mapped_column(Date, nullable=False)
    ends_on: Mapped[date] = mapped_column(Date, nullable=False)
    is_current: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false", index=True)
    booking_opens_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    booking_closes_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    booking_history: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False, default=list, server_default="[]")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class Subscription(Base):
    __tablename__ = "subscriptions"
    __table_args__ = (
        Index(
            "uq_subscriptions_one_live_per_student_term",
            "student_id",
            "term_id",
            unique=True,
            postgresql_where=text("status IN ('reserved','review_payment','active')"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    student_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    term_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("terms.id"), nullable=False, index=True)
    line_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    stop_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    status: Mapped[SubscriptionStatus] = mapped_column(
        pg_enum(SubscriptionStatus, "subscription_status"),
        nullable=False,
        default=SubscriptionStatus.reserved,
        index=True,
    )
    price_piasters: Mapped[int] = mapped_column(BigInteger, nullable=False)
    hold_expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    activated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

    term: Mapped["Term"] = relationship()
    payments: Mapped[list["Payment"]] = relationship(back_populates="subscription", order_by="Payment.created_at")


class Payment(Base):
    __tablename__ = "payments"
    __table_args__ = (
        Index(
            "uq_payments_reference_not_rejected",
            "reference_number",
            unique=True,
            postgresql_where=text("status <> 'rejected'"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    subscription_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("subscriptions.id"), nullable=False, index=True
    )
    student_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    method: Mapped[PaymentMethod] = mapped_column(pg_enum(PaymentMethod, "payment_method"), nullable=False)
    reference_number: Mapped[str] = mapped_column(String(100), nullable=False)
    amount_piasters: Mapped[int] = mapped_column(BigInteger, nullable=False)
    paid_on: Mapped[date] = mapped_column(Date, nullable=False)
    payer_name: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[PaymentStatus] = mapped_column(
        pg_enum(PaymentStatus, "payment_status"),
        nullable=False,
        default=PaymentStatus.pending_review,
        index=True,
    )
    rejection_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    file_name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    file_content_type: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    file_size_bytes: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    file_storage_key: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    reviewed_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    reviewed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, index=True)

    subscription: Mapped["Subscription"] = relationship(back_populates="payments")


class PaymentSetting(Base):
    __tablename__ = "payment_settings"

    key: Mapped[str] = mapped_column(String(50), primary_key=True)
    value: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)


request_reference_seq = Sequence("request_reference_seq", metadata=Base.metadata)


class Request(Base):
    __tablename__ = "requests"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    reference: Mapped[str] = mapped_column(String(30), nullable=False, unique=True)
    kind: Mapped[RequestKind] = mapped_column(pg_enum(RequestKind, "request_kind"), nullable=False, index=True)
    status: Mapped[RequestStatus] = mapped_column(pg_enum(RequestStatus, "request_status"), nullable=False, index=True)
    student_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    subscription_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("subscriptions.id"), nullable=True, index=True
    )
    language: Mapped[str] = mapped_column(String(2), nullable=False, default="ar")
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # Line change fields
    target_line_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    target_stop_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    duration: Mapped[Optional[LineChangeDuration]] = mapped_column(
        pg_enum(LineChangeDuration, "line_change_duration"), nullable=True
    )
    starts_on: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    ends_on: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    applied_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    student_phone: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    guardian_name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    guardian_phone: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    guardian_consent: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)
    guardian_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    guardian_decision: Mapped[Optional[GuardianDecision]] = mapped_column(
        pg_enum(GuardianDecision, "guardian_decision"), nullable=True
    )
    guardian_decided_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    # Refund fields
    refund_reason: Mapped[Optional[RefundReason]] = mapped_column(
        pg_enum(RefundReason, "refund_reason"), nullable=True
    )
    deduction_percent: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    estimated_refund_piasters: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    approved_refund_piasters: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    # Complaint & model permit fields
    category: Mapped[Optional[ComplaintCategory]] = mapped_column(
        pg_enum(ComplaintCategory, "complaint_category"), nullable=True
    )
    line_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    happened_on: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    extra_meta: Mapped[Optional[dict[str, Any]]] = mapped_column(JSONB, nullable=True)
    # Office handling
    handled_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    handled_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

    events: Mapped[list["RequestEvent"]] = relationship(
        back_populates="request", order_by="RequestEvent.at", cascade="all, delete-orphan"
    )
    attachments: Mapped[list["RequestAttachment"]] = relationship(back_populates="request", cascade="all, delete-orphan")


class RequestEvent(Base):
    __tablename__ = "request_events"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    request_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("requests.id"), nullable=False, index=True)
    status: Mapped[RequestStatus] = mapped_column(pg_enum(RequestStatus, "request_status"), nullable=False)
    by: Mapped[RequestActor] = mapped_column(pg_enum(RequestActor, "request_actor"), nullable=False)
    actor_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    request: Mapped["Request"] = relationship(back_populates="events")


class RequestAttachment(Base):
    __tablename__ = "request_attachments"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    request_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("requests.id"), nullable=False, index=True)
    file_name: Mapped[str] = mapped_column(String(255), nullable=False)
    content_type: Mapped[str] = mapped_column(String(100), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    storage_key: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    request: Mapped["Request"] = relationship(back_populates="attachments")


class SubsIdempotencyKey(Base):
    __tablename__ = "subs_idempotency_keys"
    __table_args__ = (UniqueConstraint("user_id", "key", "endpoint", name="uq_subs_idem_user_key_endpoint"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    key: Mapped[str] = mapped_column(String(100), nullable=False)
    endpoint: Mapped[str] = mapped_column(String(120), nullable=False)
    response_body: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


# =============================================================================
# 3. Pydantic Schemas
# =============================================================================
class SubscribeIn(BaseModel):
    line_id: uuid.UUID
    stop_id: uuid.UUID


class BookingWindowIn(BaseModel):
    action: str = Field(pattern="^(open|extend|close)$")
    opens_at: Optional[datetime] = None
    closes_at: Optional[datetime] = None
    note: Optional[str] = Field(default=None, max_length=500)


class ReceiptFileIn(BaseModel):
    file_name: str = Field(max_length=255)
    content_type: str
    data_base64: str


class ReceiptIn(BaseModel):
    subscription_id: uuid.UUID
    method: PaymentMethod
    reference_number: str = Field(min_length=1, max_length=100)
    amount_piasters: int = Field(gt=0)
    paid_on: date
    payer_name: str = Field(min_length=1, max_length=255)
    receipt: ReceiptFileIn


class LineChangeIn(BaseModel):
    line_id: uuid.UUID
    stop_id: uuid.UUID
    duration: LineChangeDuration
    starts_on: date
    ends_on: Optional[date] = None
    reason: str = Field(min_length=3, max_length=1000)
    student_phone: str
    guardian_name: str
    guardian_phone: str


class RefundIn(BaseModel):
    reason: RefundReason
    description: str = Field(min_length=3, max_length=2000)
    guardian_name: str
    guardian_phone: str
    documents: list[ReceiptFileIn] = []


class ComplaintIn(BaseModel):
    category: ComplaintCategory
    line_id: Optional[uuid.UUID] = None
    description: str = Field(min_length=3, max_length=2000)
    happened_on: date
    attachments: list[ReceiptFileIn] = []


class ModelPermitIn(BaseModel):
    title: str = Field(min_length=3, max_length=200)
    description: str = Field(min_length=3, max_length=2000)
    permit_date: date
    attachments: list[ReceiptFileIn] = []


class GuardianDecisionIn(BaseModel):
    note: Optional[str] = Field(default=None, max_length=500)


class PaymentDecisionIn(BaseModel):
    decision: str = Field(pattern="^(approve|reject)$")
    reason: Optional[str] = None


class OfficePaymentIn(BaseModel):
    subscription_id: uuid.UUID
    reference_number: str = Field(min_length=1, max_length=100)
    amount_piasters: int = Field(gt=0)
    paid_on: date
    payer_name: str


class RequestActionIn(BaseModel):
    action: str = Field(pattern="^(open|approve|reject|resolve)$")
    note: Optional[str] = Field(default=None, max_length=1000)
    refund_piasters: Optional[int] = Field(default=None, ge=0)


# =============================================================================
# 4. Shared Auth, Language, Idempotency & Cross-Module Helpers
# =============================================================================
@dataclass
class CurrentUser:
    id: uuid.UUID
    role: str
    name: str = ""


def get_current_user() -> CurrentUser:
    raise err(501, "AUTH_NOT_INTEGRATED", "Replace get_current_user with Mahmoud's auth dependency")


def require_roles(*roles: str) -> Callable:
    def dep(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
        if user.role not in roles:
            raise err(403, "FORBIDDEN", "Not allowed for this role")
        return user

    return dep


def get_lang(accept_language: str = Header(default="ar")) -> str:
    return "en" if accept_language.strip().lower().startswith("en") else "ar"


def idempotency_key(idempotency_key_header: Optional[str] = Header(default=None, alias="Idempotency-Key")) -> Optional[str]:
    return idempotency_key_header


async def run_idempotent(
    session: AsyncSession,
    user_id: uuid.UUID,
    key: Optional[str],
    endpoint: str,
    fn: Callable[[], Awaitable[dict[str, Any]]],
) -> dict[str, Any]:
    if not key:
        return await fn()
    stmt = select(SubsIdempotencyKey).where(
        SubsIdempotencyKey.user_id == user_id,
        SubsIdempotencyKey.key == key,
        SubsIdempotencyKey.endpoint == endpoint,
    )
    found = await session.scalar(stmt)
    if found:
        return found.response_body
    computed = await fn()
    encoded = jsonable_encoder(computed)
    try:
        session.add(
            SubsIdempotencyKey(
                user_id=user_id,
                key=key,
                endpoint=endpoint,
                response_body=encoded,
            )
        )
        await session.commit()
    except IntegrityError:
        await session.rollback()
        found = await session.scalar(stmt)
        if found:
            return found.response_body
    return encoded


async def line_info(session: AsyncSession, line_id: uuid.UUID, lock: bool = False):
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


async def seats_taken(session: AsyncSession, line_id: uuid.UUID) -> int:
    val = await session.scalar(
        select(func.count())
        .select_from(Subscription)
        .where(Subscription.line_id == line_id, Subscription.status.in_(LIVE_SUB_STATUSES))
    )
    return int(val or 0)


async def user_basic(session: AsyncSession, user_id: uuid.UUID) -> dict[str, Any]:
    res = await session.execute(text("SELECT name, identifier, phone FROM users WHERE id = :i"), {"i": user_id})
    row = res.first()
    return (
        {"name": row.name, "identifier": row.identifier, "phone": row.phone}
        if row
        else {"name": "", "identifier": "", "phone": None}
    )


async def user_by_identifier(session: AsyncSession, identifier: str) -> Optional[uuid.UUID]:
    return await session.scalar(
        text("SELECT id FROM users WHERE identifier = :i LIMIT 1"), {"i": identifier.strip()}
    )


async def guardian_user_for(session: AsyncSession, student_id: uuid.UUID) -> Optional[uuid.UUID]:
    return await session.scalar(
        text("SELECT guardian_user_id FROM guardians WHERE student_id = :s LIMIT 1"), {"s": student_id}
    )


async def children_for_guardian(session: AsyncSession, guardian_id: uuid.UUID) -> list[dict[str, Any]]:
    res = await session.execute(
        text("SELECT student_id FROM guardians WHERE guardian_user_id = :g"),
        {"g": guardian_id},
    )
    return [{"student_id": r.student_id} for r in res.all()]


def pick_lang(lang: str, ar: Optional[str], en: Optional[str]) -> Optional[str]:
    return (en or ar) if lang == "en" else (ar or en)


def decode_file(f: ReceiptFileIn, allowed: set[str]) -> bytes:
    if f.content_type not in allowed:
        raise err(422, "VALIDATION_ERROR", "unsupported file type")
    try:
        data = base64.b64decode(f.data_base64, validate=True)
    except (binascii.Error, ValueError):
        raise err(422, "VALIDATION_ERROR", "file is not valid base64")
    if len(data) > MAX_FILE_BYTES:
        raise err(413, "RECEIPT_TOO_LARGE")
    return data


def store_file(data: bytes) -> str:
    key = uuid.uuid4().hex
    os.makedirs(UPLOAD_DIR, exist_ok=True)
    with open(os.path.join(UPLOAD_DIR, key), "wb") as fh:
        fh.write(data)
    return key


def file_url(storage_key: Optional[str]) -> Optional[str]:
    return f"/api/v1/files/{storage_key}" if storage_key else None


# =============================================================================
# 5A. Booking Window & Subscriptions
# =============================================================================
async def expire_stale_holds(session: AsyncSession) -> None:
    res = await session.execute(
        text(
            "UPDATE subscriptions SET status = 'expired', updated_at = now() "
            "WHERE status = 'reserved' AND hold_expires_at < now()"
        )
    )
    if res.rowcount:
        await session.commit()


async def current_term(session: AsyncSession) -> Term:
    term = await session.scalar(select(Term).where(Term.is_current.is_(True)).limit(1))
    if not term:
        raise err(409, "NO_CURRENT_TERM", "No current term is configured")
    return term


def compute_booking_status(term: Term, now: Optional[datetime] = None) -> str:
    now = now or utcnow()
    if term.booking_opens_at is None or term.booking_closes_at is None:
        return "not_open"
    if now < term.booking_opens_at:
        return "not_open"
    if now <= term.booking_closes_at:
        return "open"
    return "closed"


async def get_booking_window(session: AsyncSession, include_history: bool = False) -> dict[str, Any]:
    term = await current_term(session)
    now = utcnow()
    status = compute_booking_status(term, now)
    hist = list(reversed(term.booking_history or [])) if include_history else []
    return {
        "term_name": term.name,
        "status": status,
        "opens_at": term.booking_opens_at,
        "closes_at": term.booking_closes_at,
        "history": hist,
    }


async def update_booking_window(session: AsyncSession, user: CurrentUser, body: BookingWindowIn) -> dict[str, Any]:
    term = await session.scalar(select(Term).where(Term.is_current.is_(True)).with_for_update().limit(1))
    if not term:
        raise err(409, "NO_CURRENT_TERM")
    now = utcnow()
    current_status = compute_booking_status(term, now)

    if body.action == "open":
        opens = body.opens_at or now
        closes = body.closes_at
        if closes is None or closes <= opens:
            raise err(422, "INVALID_WINDOW", "closes_at must be after opens_at")
        term.booking_opens_at = opens
        term.booking_closes_at = closes
        audit_action = "booking_opened"
    elif body.action == "extend":
        if term.booking_opens_at is None and term.booking_closes_at is None:
            raise err(422, "NEVER_OPENED", "Booking window has never been opened")
        if body.closes_at is None:
            raise err(422, "INVALID_WINDOW", "closes_at is required for extend")
        base_close = term.booking_closes_at or now
        if body.closes_at <= base_close:
            raise err(422, "EXTEND_MUST_BE_LATER", "New closes_at must be later than current closes_at")
        term.booking_closes_at = body.closes_at
        audit_action = "booking_extended"
    else:  # close
        if current_status == "closed":
            raise err(409, "ALREADY_CLOSED", "Booking window is already closed")
        if term.booking_opens_at is None:
            term.booking_opens_at = now
        term.booking_closes_at = now
        audit_action = "booking_closed"

    history_entry = {
        "action": body.action,
        "opens_at": term.booking_opens_at.isoformat() if term.booking_opens_at else None,
        "closes_at": term.booking_closes_at.isoformat() if term.booking_closes_at else None,
        "by_name": user.name or str(user.id),
        "note": body.note,
        "at": now.isoformat(),
    }
    term.booking_history = [*(term.booking_history or []), history_entry]
    await record_audit(session, user.id, audit_action, "booking", term.name, body.note or "")
    await session.commit()
    if body.action in ("open", "extend"):
        emit_event("notification.new", {"kind": "booking_window", "term": term.name})
    return await get_booking_window(session, include_history=True)


def payment_out(p: Payment) -> dict[str, Any]:
    return {
        "payment_id": str(p.id),
        "subscription_id": str(p.subscription_id),
        "method": p.method.value,
        "reference_number": p.reference_number,
        "amount_piasters": p.amount_piasters,
        "paid_on": p.paid_on,
        "payer_name": p.payer_name,
        "status": p.status.value,
        "rejection_reason": p.rejection_reason,
        "file_name": p.file_name,
        "created_at": p.created_at,
        "reviewed_at": p.reviewed_at,
    }


async def subscription_out(session: AsyncSession, s: Subscription, lang: str = "ar") -> dict[str, Any]:
    line = await line_info(session, s.line_id)
    stop_res = await session.execute(text("SELECT ar_name, en_name FROM stops WHERE id = :i"), {"i": s.stop_id})
    stop = stop_res.first()
    latest = s.payments[-1] if s.payments else None
    return {
        "id": str(s.id),
        "status": s.status.value,
        "line_id": str(s.line_id),
        "line": pick_lang(lang, line.ar_name, line.en_name) if line else None,
        "line_code": line.code if line else None,
        "stop_id": str(s.stop_id),
        "stop_name": pick_lang(lang, stop.ar_name, stop.en_name) if stop else None,
        "price_piasters": s.price_piasters,
        "hold_expires_at": s.hold_expires_at,
        "activated_at": s.activated_at,
        "term": s.term.name,
        "latest_payment": payment_out(latest) if latest else None,
    }


def _sub_load_opts():
    return (selectinload(Subscription.term), selectinload(Subscription.payments))


async def my_subscription(session: AsyncSession, student_id: uuid.UUID, lang: str) -> dict[str, Any]:
    await expire_stale_holds(session)
    s = await session.scalar(
        select(Subscription)
        .options(*_sub_load_opts())
        .where(Subscription.student_id == student_id)
        .order_by(Subscription.created_at.desc())
        .limit(1)
    )
    return {"subscription": await subscription_out(session, s, lang) if s else None}


async def create_subscription(session: AsyncSession, student_id: uuid.UUID, body: SubscribeIn, lang: str) -> dict[str, Any]:
    await expire_stale_holds(session)
    term = await current_term(session)
    if compute_booking_status(term) != "open":
        raise err(409, "BOOKING_CLOSED", "Booking window is not currently open")

    line = await line_info(session, body.line_id, lock=True)
    if not line or not line.is_active:
        raise err(404, "LINE_NOT_FOUND")
    if not await stop_info(session, body.stop_id, body.line_id):
        raise err(422, "STOP_NOT_ON_LINE")
    if await session.scalar(
        select(Subscription.id).where(
            Subscription.student_id == student_id,
            Subscription.term_id == term.id,
            Subscription.status.in_(LIVE_SUB_STATUSES),
        )
    ):
        raise err(409, "ALREADY_SUBSCRIBED")
    if await seats_taken(session, body.line_id) >= int(line.total_seats):
        raise err(409, "SEAT_UNAVAILABLE")

    s = Subscription(
        student_id=student_id,
        term_id=term.id,
        line_id=body.line_id,
        stop_id=body.stop_id,
        price_piasters=int(line.price_piasters),
        hold_expires_at=utcnow() + HOLD_DURATION,
    )
    session.add(s)
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise err(409, "ALREADY_SUBSCRIBED")
    s_loaded = await session.scalar(
        select(Subscription).options(*_sub_load_opts()).where(Subscription.id == s.id)
    )
    return await subscription_out(session, s_loaded, lang)


async def cancel_subscription(session: AsyncSession, student_id: uuid.UUID, sub_id: uuid.UUID, lang: str) -> dict[str, Any]:
    await expire_stale_holds(session)
    s = await session.scalar(
        select(Subscription).options(*_sub_load_opts()).where(Subscription.id == sub_id)
    )
    if not s or s.student_id != student_id:
        raise err(404, "NOT_FOUND")
    if s.status != SubscriptionStatus.reserved:
        raise err(409, "NOT_CANCELLABLE")
    s.status, s.cancelled_at = SubscriptionStatus.cancelled, utcnow()
    await session.commit()
    s_loaded = await session.scalar(
        select(Subscription).options(*_sub_load_opts()).where(Subscription.id == sub_id)
    )
    return await subscription_out(session, s_loaded, lang)


async def active_subscription(session: AsyncSession, student_id: uuid.UUID, load_term: bool = False) -> Optional[Subscription]:
    q = select(Subscription).where(
        Subscription.student_id == student_id, Subscription.status == SubscriptionStatus.active
    )
    if load_term:
        q = q.options(selectinload(Subscription.term))
    return await session.scalar(q.limit(1))


async def get_effective_line(
    session: AsyncSession, student_id: uuid.UUID, on: Optional[date] = None
) -> Optional[tuple[uuid.UUID, uuid.UUID]]:
    on = on or cairo_today()
    sub = await active_subscription(session, student_id)
    if not sub:
        return None
    temp = await session.scalar(
        select(Request)
        .where(
            Request.student_id == student_id,
            Request.kind == RequestKind.change_line,
            Request.status == RequestStatus.approved,
            Request.duration == LineChangeDuration.temporary,
            Request.starts_on <= on,
            Request.ends_on >= on,
        )
        .order_by(Request.handled_at.desc())
        .limit(1)
    )
    return (temp.target_line_id, temp.target_stop_id) if temp and temp.target_line_id and temp.target_stop_id else (sub.line_id, sub.stop_id)


# =============================================================================
# 5B. Payments & Receipts
# =============================================================================
async def payment_instructions(session: AsyncSession, student_id: uuid.UUID) -> dict[str, Any]:
    row = await session.get(PaymentSetting, "instructions")
    data = {**DEFAULT_PAYMENT_INSTRUCTIONS, **(row.value if row else {})}
    sub = await session.scalar(
        select(Subscription)
        .where(Subscription.student_id == student_id, Subscription.status.in_(("reserved", "review_payment")))
        .order_by(Subscription.created_at.desc())
        .limit(1)
    )
    data["amount_piasters"] = sub.price_piasters if sub else None
    return data


async def my_payments(session: AsyncSession, student_id: uuid.UUID) -> list[dict[str, Any]]:
    res = await session.scalars(
        select(Payment).where(Payment.student_id == student_id).order_by(Payment.created_at.desc())
    )
    return [payment_out(p) for p in res.all()]


async def submit_receipt(session: AsyncSession, student_id: uuid.UUID, body: ReceiptIn) -> dict[str, Any]:
    if body.method == PaymentMethod.card_at_office:
        raise err(422, "VALIDATION_ERROR", "office card payments are recorded by Finance")
    await expire_stale_holds(session)
    sub = await session.scalar(
        select(Subscription).where(Subscription.id == body.subscription_id).with_for_update()
    )
    if not sub or sub.student_id != student_id:
        raise err(404, "NOT_FOUND")
    if sub.status == SubscriptionStatus.expired:
        raise err(409, "HOLD_EXPIRED")
    if sub.status != SubscriptionStatus.reserved:
        raise err(409, "NOT_AWAITING_PAYMENT")
    if body.amount_piasters < sub.price_piasters:
        raise err(422, "AMOUNT_MISMATCH")
    if await session.scalar(
        select(Payment.id).where(
            Payment.reference_number == body.reference_number, Payment.status != PaymentStatus.rejected
        )
    ):
        raise err(409, "RECEIPT_ALREADY_USED")
    data = decode_file(body.receipt, ALLOWED_RECEIPT_TYPES)
    p = Payment(
        subscription_id=sub.id,
        student_id=student_id,
        method=body.method,
        reference_number=body.reference_number,
        amount_piasters=body.amount_piasters,
        paid_on=body.paid_on,
        payer_name=body.payer_name,
        file_name=body.receipt.file_name,
        file_content_type=body.receipt.content_type,
        file_size_bytes=len(data),
        file_storage_key=store_file(data),
    )
    session.add(p)
    sub.status = SubscriptionStatus.review_payment
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise err(409, "RECEIPT_ALREADY_USED")
    await session.refresh(p)
    return payment_out(p)


async def _student_ids_matching(session: AsyncSession, q: str) -> list[uuid.UUID]:
    res = await session.execute(
        text("SELECT id FROM users WHERE identifier ILIKE :q OR name ILIKE :q"), {"q": f"%{q}%"}
    )
    return [r.id for r in res.all()]


async def admin_payment_out(session: AsyncSession, p: Payment, lang: str = "ar", detail: bool = False) -> dict[str, Any]:
    sub = p.subscription
    stu = await user_basic(session, p.student_id)
    rev_name = (await user_basic(session, p.reviewed_by))["name"] if p.reviewed_by else None
    out: dict[str, Any] = {
        **payment_out(p),
        "student": {"student_id": str(p.student_id), **stu},
        "reviewed_by_name": rev_name,
        "file_content_type": p.file_content_type,
        "file_url": file_url(p.file_storage_key),
    }
    if detail:
        line = await line_info(session, sub.line_id)
        stop_res = await session.execute(text("SELECT ar_name, en_name FROM stops WHERE id = :i"), {"i": sub.stop_id})
        stop = stop_res.first()
        others = [payment_out(o) for o in sub.payments if o.id != p.id]
        out.update(
            {
                "line": pick_lang(lang, line.ar_name, line.en_name) if line else None,
                "stop_name": pick_lang(lang, stop.ar_name, stop.en_name) if stop else None,
                "price_piasters": sub.price_piasters,
                "subscription_status": sub.status.value,
                "other_payments": others,
            }
        )
    return out


async def admin_list_payments(
    session: AsyncSession, status: Optional[str], q: Optional[str], page: int, page_size: int
) -> dict[str, Any]:
    base = select(Payment)
    if status:
        try:
            base = base.where(Payment.status == PaymentStatus(status))
        except ValueError:
            raise err(422, "VALIDATION_ERROR", "unknown status")
    if q:
        ids = await _student_ids_matching(session, q)
        base = base.where(
            or_(Payment.student_id.in_(ids) if ids else False, Payment.reference_number.ilike(f"%{q}%"))
        )
    total = await session.scalar(select(func.count()).select_from(base.subquery()))
    pending_first = Payment.status != PaymentStatus.pending_review
    order_col = (
        func.coalesce(Payment.reviewed_at, Payment.created_at).asc()
        if not status or status == "pending_review"
        else Payment.reviewed_at.desc()
    )
    res = await session.scalars(
        base.options(selectinload(Payment.subscription))
        .order_by(pending_first, order_col)
        .limit(page_size)
        .offset((page - 1) * page_size)
    )
    rows = res.all()
    counts_res = await session.execute(select(Payment.status, func.count()).group_by(Payment.status))
    counts = dict(counts_res.all())
    return {
        "items": [await admin_payment_out(session, p) for p in rows],
        "total": int(total or 0),
        "counts": {s.value: int(counts.get(s, 0)) for s in PaymentStatus},
    }


async def admin_get_payment(session: AsyncSession, payment_id: uuid.UUID, lang: str) -> dict[str, Any]:
    p = await session.scalar(
        select(Payment)
        .options(selectinload(Payment.subscription).selectinload(Subscription.payments))
        .where(Payment.id == payment_id)
    )
    if not p:
        raise err(404, "NOT_FOUND")
    return await admin_payment_out(session, p, lang, detail=True)


async def admin_decide_payment(
    session: AsyncSession, user: CurrentUser, payment_id: uuid.UUID, body: PaymentDecisionIn
) -> dict[str, Any]:
    p = await session.scalar(
        select(Payment)
        .options(selectinload(Payment.subscription).selectinload(Subscription.payments))
        .where(Payment.id == payment_id)
        .with_for_update()
    )
    if not p:
        raise err(404, "NOT_FOUND")
    if p.status != PaymentStatus.pending_review:
        raise err(409, "PAYMENT_ALREADY_REVIEWED")
    sub, now = p.subscription, utcnow()
    p.reviewed_by, p.reviewed_at = user.id, now
    if body.decision == "approve":
        p.status = PaymentStatus.approved
        sub.status, sub.activated_at, sub.hold_expires_at = SubscriptionStatus.active, now, None
        action, event = "payment_approved", "payment_approved"
    else:
        if not body.reason or len(body.reason.strip()) < 3:
            raise err(422, "REASON_REQUIRED")
        p.status, p.rejection_reason = PaymentStatus.rejected, body.reason.strip()
        sub.status, sub.hold_expires_at = SubscriptionStatus.reserved, now + HOLD_DURATION
        action, event = "payment_rejected", "payment_rejected"
    await record_audit(session, user.id, action, "payments", str(p.id), p.reference_number)
    await session.commit()
    emit_event("notification.new", {"user_id": str(p.student_id), "kind": event})
    return await admin_get_payment(session, payment_id, "ar")


async def admin_awaiting_booking(session: AsyncSession, identifier: str, lang: str) -> dict[str, Any]:
    await expire_stale_holds(session)
    sid = await user_by_identifier(session, identifier)
    if not sid:
        raise err(404, "STUDENT_NOT_FOUND")
    sub = await session.scalar(
        select(Subscription)
        .options(*_sub_load_opts())
        .where(Subscription.student_id == sid, Subscription.status == SubscriptionStatus.reserved)
        .limit(1)
    )
    if not sub:
        raise err(409, "NOT_AWAITING_PAYMENT")
    out = await subscription_out(session, sub, lang)
    out["student"] = {"student_id": str(sid), **(await user_basic(session, sid))}
    return out


async def admin_office_payment(session: AsyncSession, user: CurrentUser, body: OfficePaymentIn) -> dict[str, Any]:
    await expire_stale_holds(session)
    sub = await session.scalar(
        select(Subscription).where(Subscription.id == body.subscription_id).with_for_update()
    )
    if not sub:
        raise err(404, "NOT_FOUND")
    if sub.status == SubscriptionStatus.expired:
        raise err(409, "HOLD_EXPIRED")
    if sub.status != SubscriptionStatus.reserved:
        raise err(409, "NOT_AWAITING_PAYMENT")
    if body.amount_piasters < sub.price_piasters:
        raise err(422, "AMOUNT_MISMATCH")
    if await session.scalar(
        select(Payment.id).where(
            Payment.reference_number == body.reference_number, Payment.status != PaymentStatus.rejected
        )
    ):
        raise err(409, "RECEIPT_ALREADY_USED")
    now = utcnow()
    p = Payment(
        subscription_id=sub.id,
        student_id=sub.student_id,
        method=PaymentMethod.card_at_office,
        reference_number=body.reference_number,
        amount_piasters=body.amount_piasters,
        paid_on=body.paid_on,
        payer_name=body.payer_name,
        status=PaymentStatus.approved,
        reviewed_by=user.id,
        reviewed_at=now,
    )
    session.add(p)
    sub.status, sub.activated_at, sub.hold_expires_at = SubscriptionStatus.active, now, None
    await record_audit(session, user.id, "office_payment", "payments", str(sub.id), body.reference_number)
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise err(409, "RECEIPT_ALREADY_USED")
    emit_event("notification.new", {"user_id": str(sub.student_id), "kind": "payment_approved"})
    return await admin_get_payment(session, p.id, "ar")


# =============================================================================
# 5C. Digital Card (Ed25519 Signed QR, 30s)
# =============================================================================
_card_key: Optional[Ed25519PrivateKey] = None


def _signing_key() -> Ed25519PrivateKey:
    global _card_key
    if _card_key is None:
        raw = os.getenv("CARD_ED25519_PRIVATE_KEY")
        if raw:
            _card_key = Ed25519PrivateKey.from_private_bytes(base64.b64decode(raw))
        else:
            log.warning("CARD_ED25519_PRIVATE_KEY not set - using an ephemeral dev key")
            _card_key = Ed25519PrivateKey.generate()
    return _card_key


def _b64u(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _b64u_decode(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def issue_card_token(student_id: uuid.UUID, sub_id: uuid.UUID, line_id: uuid.UUID) -> tuple[str, datetime]:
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


async def verify_card_token(session: AsyncSession, token: str) -> dict[str, Any]:
    try:
        prefix, p64, s64 = token.split(".")
        if prefix != CARD_PREFIX:
            raise ValueError
        payload = _b64u_decode(p64)
        _signing_key().public_key().verify(_b64u_decode(s64), payload)
        data = json.loads(payload)
        student_id, sub_id = uuid.UUID(data["sid"]), uuid.UUID(data["sub"])
        exp = int(data["exp"])
    except (ValueError, KeyError, InvalidSignature, binascii.Error, json.JSONDecodeError):
        raise err(400, "CARD_INVALID")
    if utcnow().timestamp() > exp:
        raise err(400, "CARD_EXPIRED")
    sub = await session.get(Subscription, sub_id)
    if not sub or sub.student_id != student_id or sub.status != SubscriptionStatus.active:
        raise err(400, "CARD_INVALID")
    eff = await get_effective_line(session, student_id)
    eff_line_id = eff[0] if eff else sub.line_id
    return {"student_id": student_id, "subscription_id": sub_id, "line_id": eff_line_id}


async def my_card(session: AsyncSession, student_id: uuid.UUID, lang: str) -> dict[str, Any]:
    await expire_stale_holds(session)
    sub = await active_subscription(session, student_id, load_term=True)
    if not sub:
        raise err(403, "NOT_SUBSCRIBED")
    eff = await get_effective_line(session, student_id)
    line_id, stop_id = eff or (sub.line_id, sub.stop_id)
    line = await line_info(session, line_id)
    stop_res = await session.execute(text("SELECT ar_name, en_name FROM stops WHERE id = :i"), {"i": stop_id})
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
        "term": sub.term.name,
        "valid_until": sub.term.ends_on,
        "qr": {"token": token, "expires_at": exp},
    }


# =============================================================================
# 5D. Requests, Parent Approvals & Office Queue
# =============================================================================
def _title(kind: RequestKind, lang: str) -> str:
    ar, en = REQUEST_TITLES[kind.value]
    return en if lang == "en" else ar


def deduction_for(d: date) -> int:
    if d < REFUND_SCHEDULE[0]["from"]:
        return 0
    for row in REFUND_SCHEDULE:
        if row["to"] is None or d <= row["to"]:
            return int(row["deduction_percent"])
    return 100


async def paid_piasters(session: AsyncSession, sub: Subscription) -> int:
    val = await session.scalar(
        select(func.coalesce(func.sum(Payment.amount_piasters), 0)).where(
            Payment.subscription_id == sub.id, Payment.status == PaymentStatus.approved
        )
    )
    return int(val or 0)


def _req_load_opts():
    return (selectinload(Request.events), selectinload(Request.attachments))


async def request_out(session: AsyncSession, r: Request, lang: str = "ar") -> dict[str, Any]:
    out: dict[str, Any] = {
        "request_id": str(r.id),
        "reference": r.reference,
        "kind": r.kind.value,
        "status": r.status.value,
        "title": _title(r.kind, lang),
        "description": r.description,
        "language": r.language,
        "created_at": r.created_at,
        "updated_at": r.updated_at,
        "timeline": [{"status": e.status.value, "at": e.at, "by": e.by.value, "note": e.note} for e in r.events],
        "attachments": [
            {
                "attachment_id": str(a.id),
                "file_name": a.file_name,
                "content_type": a.content_type,
                "size_bytes": a.size_bytes,
                "url": file_url(a.storage_key),
            }
            for a in r.attachments
        ],
    }
    if r.kind == RequestKind.change_line:
        line = await line_info(session, r.target_line_id) if r.target_line_id else None
        out.update(
            {
                "line_id": str(r.target_line_id) if r.target_line_id else None,
                "stop_id": str(r.target_stop_id) if r.target_stop_id else None,
                "line": pick_lang(lang, line.ar_name, line.en_name) if line else None,
                "duration": r.duration.value if r.duration else None,
                "starts_on": r.starts_on,
                "ends_on": r.ends_on,
                "student_phone": r.student_phone,
                "guardian_name": r.guardian_name,
                "guardian_phone": r.guardian_phone,
            }
        )
    elif r.kind == RequestKind.refund:
        out.update(
            {
                "reason": r.refund_reason.value if r.refund_reason else None,
                "deduction_percent": r.deduction_percent,
                "estimated_refund_piasters": r.estimated_refund_piasters,
                "approved_refund_piasters": r.approved_refund_piasters,
                "guardian_name": r.guardian_name,
                "guardian_phone": r.guardian_phone,
                "payout_days": PAYOUT_DAYS,
            }
        )
    elif r.kind == RequestKind.complaint:
        out.update(
            {
                "category": r.category.value if r.category else None,
                "line_id": str(r.line_id) if r.line_id else None,
                "happened_on": r.happened_on,
            }
        )
    else:
        out.update({"extra_meta": r.extra_meta})
    return out


def _add_event(
    r: Request,
    status: RequestStatus,
    by: RequestActor,
    user_id: Optional[uuid.UUID],
    note: Optional[str] = None,
) -> None:
    r.status = status
    r.events.append(RequestEvent(status=status, by=by, actor_user_id=user_id, note=note))


async def _next_reference(session: AsyncSession) -> str:
    n = await session.scalar(select(request_reference_seq.next_value()))
    return f"REQ-{datetime.now(CAIRO).year}-{int(n):04d}"


async def _assert_none_open(session: AsyncSession, student_id: uuid.UUID, kind: RequestKind) -> None:
    if await session.scalar(
        select(Request.id).where(
            Request.student_id == student_id,
            Request.kind == kind,
            Request.status.in_(OPEN_REQUEST_STATUSES),
        )
    ):
        raise err(409, "REQUEST_ALREADY_OPEN")


def _save_attachments(r: Request, files: list[ReceiptFileIn], allowed: set[str]) -> None:
    if len(files) > MAX_ATTACHMENTS:
        raise err(422, "VALIDATION_ERROR", f"at most {MAX_ATTACHMENTS} files")
    for f in files:
        data = decode_file(f, allowed)
        r.attachments.append(
            RequestAttachment(
                file_name=f.file_name,
                content_type=f.content_type,
                size_bytes=len(data),
                storage_key=store_file(data),
            )
        )


async def _commit_new_request(session: AsyncSession, r: Request, lang: str, event_kind: str = "request_update") -> dict[str, Any]:
    session.add(r)
    await session.commit()
    r_loaded = await session.scalar(
        select(Request).options(*_req_load_opts()).where(Request.id == r.id)
    )
    emit_event("notification.new", {"user_id": str(r.student_id), "kind": event_kind, "request_id": str(r.id)})
    return await request_out(session, r_loaded, lang)


async def refund_policy(session: AsyncSession, student_id: uuid.UUID) -> dict[str, Any]:
    today = cairo_today()
    sub = await active_subscription(session, student_id)
    paid = await paid_piasters(session, sub) if sub else None
    ded = deduction_for(today)
    return {
        "schedule": REFUND_SCHEDULE,
        "today": today,
        "deduction_percent_today": ded,
        "paid_piasters": paid,
        "estimated_refund_piasters": (paid * (100 - ded)) // 100 if paid is not None else None,
        "payout_days": PAYOUT_DAYS,
        "processing_days": PROCESSING_DAYS,
    }


async def create_line_change(session: AsyncSession, user: CurrentUser, body: LineChangeIn, lang: str) -> dict[str, Any]:
    sub = await active_subscription(session, user.id, load_term=True)
    if not sub:
        raise err(409, "NO_ACTIVE_SUBSCRIPTION")
    await _assert_none_open(session, user.id, RequestKind.change_line)
    if body.line_id == sub.line_id:
        raise err(422, "SAME_LINE")
    if not await line_info(session, body.line_id):
        raise err(404, "LINE_NOT_FOUND")
    if not await stop_info(session, body.stop_id, body.line_id):
        raise err(422, "STOP_NOT_ON_LINE")
    term = sub.term
    today = cairo_today()
    if (
        body.starts_on < today
        or body.starts_on > term.ends_on
        or (
            body.duration == LineChangeDuration.temporary
            and (not body.ends_on or body.ends_on < body.starts_on or body.ends_on > term.ends_on)
        )
    ):
        raise err(422, "INVALID_DATES")
    guardian_user = await guardian_user_for(session, user.id)
    first_status = RequestStatus.guardian_awaiting if guardian_user else RequestStatus.submitted
    r = Request(
        reference=await _next_reference(session),
        kind=RequestKind.change_line,
        student_id=user.id,
        subscription_id=sub.id,
        language=lang,
        description=body.reason,
        target_line_id=body.line_id,
        target_stop_id=body.stop_id,
        duration=body.duration,
        starts_on=body.starts_on,
        ends_on=body.ends_on if body.duration == LineChangeDuration.temporary else None,
        student_phone=body.student_phone,
        guardian_name=body.guardian_name,
        guardian_phone=body.guardian_phone,
        guardian_user_id=guardian_user,
        status=first_status,
    )
    _add_event(r, first_status, RequestActor.student, user.id)
    res = await _commit_new_request(session, r, lang)
    if guardian_user:
        emit_event("notification.new", {"user_id": str(guardian_user), "kind": "approval_needed", "request_id": str(r.id)})
    return res


async def create_refund(session: AsyncSession, user: CurrentUser, body: RefundIn, lang: str) -> dict[str, Any]:
    sub = await active_subscription(session, user.id)
    paid = await paid_piasters(session, sub) if sub else 0
    if not sub or paid <= 0:
        raise err(409, "NO_ACTIVE_SUBSCRIPTION")
    await _assert_none_open(session, user.id, RequestKind.refund)
    ded, estimated = deduction_for(cairo_today()), None
    if body.reason == RefundReason.standard:
        if ded >= 100:
            raise err(422, "REFUND_WINDOW_CLOSED")
        estimated = (paid * (100 - ded)) // 100
    elif not body.documents:
        raise err(422, "DOCUMENTS_REQUIRED")
    r = Request(
        reference=await _next_reference(session),
        kind=RequestKind.refund,
        student_id=user.id,
        subscription_id=sub.id,
        language=lang,
        description=body.description,
        refund_reason=body.reason,
        deduction_percent=ded,
        estimated_refund_piasters=estimated,
        guardian_name=body.guardian_name,
        guardian_phone=body.guardian_phone,
        status=RequestStatus.submitted,
    )
    _save_attachments(r, body.documents, ALLOWED_RECEIPT_TYPES)
    _add_event(r, RequestStatus.submitted, RequestActor.student, user.id)
    return await _commit_new_request(session, r, lang)


async def create_complaint(session: AsyncSession, user: CurrentUser, body: ComplaintIn, lang: str) -> dict[str, Any]:
    await expire_stale_holds(session)
    if body.category == ComplaintCategory.payment:
        sub = await session.scalar(
            select(Subscription)
            .where(Subscription.student_id == user.id)
            .order_by(Subscription.created_at.desc())
            .limit(1)
        )
        if not sub:
            raise err(409, "NO_SUBSCRIPTION")
    else:
        sub = await active_subscription(session, user.id)
        if not sub:
            raise err(409, "NO_ACTIVE_SUBSCRIPTION")
    if body.happened_on > cairo_today():
        raise err(422, "INVALID_DATES")
    if body.line_id and not await line_info(session, body.line_id):
        raise err(404, "LINE_NOT_FOUND")
    await _assert_none_open(session, user.id, RequestKind.complaint)
    r = Request(
        reference=await _next_reference(session),
        kind=RequestKind.complaint,
        student_id=user.id,
        subscription_id=sub.id,
        language=lang,
        description=body.description,
        category=body.category,
        line_id=body.line_id,
        happened_on=body.happened_on,
        status=RequestStatus.submitted,
    )
    _save_attachments(r, body.attachments, ALLOWED_PHOTO_TYPES | ALLOWED_RECEIPT_TYPES)
    _add_event(r, RequestStatus.submitted, RequestActor.student, user.id)
    return await _commit_new_request(session, r, lang)


async def create_model_permit(session: AsyncSession, user: CurrentUser, body: ModelPermitIn, lang: str) -> dict[str, Any]:
    sub = await active_subscription(session, user.id)
    await _assert_none_open(session, user.id, RequestKind.model_permit)
    r = Request(
        reference=await _next_reference(session),
        kind=RequestKind.model_permit,
        student_id=user.id,
        subscription_id=sub.id if sub else None,
        language=lang,
        description=body.description,
        happened_on=body.permit_date,
        extra_meta={"title": body.title, "permit_date": body.permit_date.isoformat()},
        status=RequestStatus.submitted,
    )
    _save_attachments(r, body.attachments, ALLOWED_PHOTO_TYPES | ALLOWED_RECEIPT_TYPES)
    _add_event(r, RequestStatus.submitted, RequestActor.student, user.id)
    return await _commit_new_request(session, r, lang)


async def my_requests(session: AsyncSession, student_id: uuid.UUID, kind: Optional[str], lang: str) -> list[dict[str, Any]]:
    q = select(Request).options(*_req_load_opts()).where(Request.student_id == student_id)
    if kind:
        try:
            q = q.where(Request.kind == RequestKind(kind))
        except ValueError:
            raise err(422, "VALIDATION_ERROR", "unknown kind")
    res = await session.scalars(q.order_by(Request.created_at.desc()))
    return [await request_out(session, r, lang) for r in res.all()]


async def get_my_request(session: AsyncSession, student_id: uuid.UUID, request_id: uuid.UUID, lang: str) -> dict[str, Any]:
    r = await session.scalar(select(Request).options(*_req_load_opts()).where(Request.id == request_id))
    if not r or r.student_id != student_id:
        raise err(404, "NOT_FOUND")
    return await request_out(session, r, lang)


async def withdraw_request(session: AsyncSession, student_id: uuid.UUID, request_id: uuid.UUID, lang: str) -> dict[str, Any]:
    r = await session.scalar(
        select(Request).options(*_req_load_opts()).where(Request.id == request_id).with_for_update()
    )
    if not r or r.student_id != student_id:
        raise err(404, "NOT_FOUND")
    if r.status not in (RequestStatus.guardian_awaiting, RequestStatus.submitted):
        raise err(409, "NOT_WITHDRAWABLE")
    _add_event(r, RequestStatus.withdrawn, RequestActor.student, student_id)
    await session.commit()
    r_loaded = await session.scalar(select(Request).options(*_req_load_opts()).where(Request.id == request_id))
    return await request_out(session, r_loaded, lang)


def _change_window_end(r: Request) -> Optional[datetime]:
    if not r.guardian_decided_at or r.handled_by is not None:
        return None
    ok_status = (
        r.status == RequestStatus.submitted and r.guardian_decision == GuardianDecision.approved
    ) or (r.status == RequestStatus.rejected and r.guardian_decision == GuardianDecision.refused)
    end = r.guardian_decided_at + GUARDIAN_CHANGE_WINDOW
    return end if ok_status and utcnow() < end else None


async def parent_children(session: AsyncSession, guardian_id: uuid.UUID, lang: str) -> dict[str, Any]:
    await expire_stale_holds(session)
    links = await children_for_guardian(session, guardian_id)
    children = []
    for item in links:
        sid = item["student_id"]
        stu = await user_basic(session, sid)
        sub = await session.scalar(
            select(Subscription)
            .options(*_sub_load_opts())
            .where(Subscription.student_id == sid)
            .order_by(Subscription.created_at.desc())
            .limit(1)
        )
        children.append(
            {
                "student_id": str(sid),
                **stu,
                "subscription": await subscription_out(session, sub, lang) if sub else None,
            }
        )
    return {"children": children}


async def parent_approvals(session: AsyncSession, guardian_id: uuid.UUID, lang: str) -> dict[str, Any]:
    res = await session.scalars(
        select(Request)
        .options(*_req_load_opts())
        .where(
            Request.kind == RequestKind.change_line,
            Request.guardian_user_id == guardian_id,
            or_(Request.status == RequestStatus.guardian_awaiting, Request.guardian_decided_at.is_not(None)),
        )
        .order_by(Request.created_at.desc())
    )
    approvals = []
    for r in res.all():
        stu = await user_basic(session, r.student_id)
        approvals.append(
            {
                "student_id": str(r.student_id),
                "student_name": stu["name"],
                "request": await request_out(session, r, lang),
                "can_change_until": _change_window_end(r),
            }
        )
    return {"approvals": approvals}


async def parent_decide(
    session: AsyncSession,
    guardian: CurrentUser,
    request_id: uuid.UUID,
    approve: bool,
    body: GuardianDecisionIn,
    lang: str,
) -> dict[str, Any]:
    r = await session.scalar(
        select(Request).options(*_req_load_opts()).where(Request.id == request_id).with_for_update()
    )
    if not r or r.kind != RequestKind.change_line:
        raise err(404, "NOT_FOUND")
    if r.guardian_user_id != guardian.id:
        raise err(403, "NOT_YOUR_CHILD")
    if r.status != RequestStatus.guardian_awaiting and not _change_window_end(r):
        raise err(409, "NOT_AWAITING_GUARDIAN")
    r.guardian_decision = GuardianDecision.approved if approve else GuardianDecision.refused
    r.guardian_decided_at = utcnow()
    _add_event(
        r,
        RequestStatus.submitted if approve else RequestStatus.rejected,
        RequestActor.guardian,
        guardian.id,
        body.note,
    )
    await session.commit()
    r_loaded = await session.scalar(select(Request).options(*_req_load_opts()).where(Request.id == request_id))
    emit_event("notification.new", {"user_id": str(r.student_id), "kind": "request_update", "request_id": str(r.id)})
    return {
        "approval": {
            "student_id": str(r_loaded.student_id),
            "request": await request_out(session, r_loaded, lang),
            "can_change_until": _change_window_end(r_loaded),
        }
    }


OFFICE_KINDS = {
    "finance": lambda: or_(
        Request.kind == RequestKind.refund,
        (Request.kind == RequestKind.complaint) & (Request.category == ComplaintCategory.payment),
    ),
    "transport_admin": lambda: or_(
        Request.kind.in_((RequestKind.change_line, RequestKind.model_permit)),
        (Request.kind == RequestKind.complaint) & (Request.category != ComplaintCategory.payment),
    ),
}
STAGE_STATUSES = {
    "new": (RequestStatus.submitted,),
    "in_review": (RequestStatus.in_review,),
    "closed": (RequestStatus.approved, RequestStatus.rejected, RequestStatus.resolved),
}
SUGGESTED_REPLIES = {
    "ar": {
        "open": "جاري مراجعة طلبك.",
        "approve": "تمت الموافقة على طلبك.",
        "reject": "نعتذر، لا يمكن قبول الطلب.",
        "resolve": "تم حل الشكوى. شكراً لتواصلك.",
    },
    "en": {
        "open": "Your request is being reviewed.",
        "approve": "Your request has been approved.",
        "reject": "Sorry, we can't accept this request.",
        "resolve": "Your complaint has been resolved.",
    },
}


def _office_visible(role: str, r: Request) -> bool:
    if r.status == RequestStatus.guardian_awaiting:
        return False
    if role == "super_admin":
        return True
    cond_kind = (r.kind == RequestKind.refund) or (
        r.kind == RequestKind.complaint and r.category == ComplaintCategory.payment
    )
    return cond_kind if role == "finance" else not cond_kind


def _stage(r: Request) -> str:
    if r.status == RequestStatus.submitted:
        return "new"
    if r.status == RequestStatus.in_review:
        return "in_review"
    return "closed"


def _allowed_actions(r: Request) -> list[str]:
    if r.status in (
        RequestStatus.approved,
        RequestStatus.rejected,
        RequestStatus.resolved,
        RequestStatus.withdrawn,
        RequestStatus.guardian_awaiting,
    ):
        return []
    end = ["resolve", "reject"] if r.kind == RequestKind.complaint else ["approve", "reject"]
    return (["open"] if r.status == RequestStatus.submitted else []) + end


async def admin_request_row(session: AsyncSession, r: Request, lang: str) -> dict[str, Any]:
    stu = await user_basic(session, r.student_id)
    handled_name = (await user_basic(session, r.handled_by))["name"] if r.handled_by else None
    return {
        "request_id": str(r.id),
        "reference": r.reference,
        "kind": r.kind.value,
        "status": r.status.value,
        "stage": _stage(r),
        "title": _title(r.kind, lang),
        "student": {"name": stu["name"], "identifier": stu["identifier"]},
        "received_at": r.created_at,
        "updated_at": r.updated_at,
        "handled_by_name": handled_name,
    }


async def admin_list_requests(
    session: AsyncSession,
    user: CurrentUser,
    kinds: list[str],
    stage: Optional[str],
    q: Optional[str],
    page: int,
    page_size: int,
    lang: str,
) -> dict[str, Any]:
    base = select(Request).where(Request.status.not_in((RequestStatus.guardian_awaiting, RequestStatus.withdrawn)))
    if user.role in OFFICE_KINDS:
        base = base.where(OFFICE_KINDS[user.role]())
    if kinds:
        base = base.where(Request.kind.in_([RequestKind(k) for k in kinds if k in RequestKind._value2member_map_]))
    if stage in STAGE_STATUSES:
        base = base.where(Request.status.in_(STAGE_STATUSES[stage]))
    if q:
        ids = await _student_ids_matching(session, q)
        base = base.where(or_(Request.student_id.in_(ids) if ids else False, Request.reference.ilike(f"%{q}%")))
    total = await session.scalar(select(func.count()).select_from(base.subquery()))
    res = await session.scalars(
        base.order_by(Request.created_at.desc()).limit(page_size).offset((page - 1) * page_size)
    )
    rows = res.all()
    counts_res = await session.execute(
        select(Request.status, func.count())
        .where(Request.status.in_([s for ss in STAGE_STATUSES.values() for s in ss]))
        .group_by(Request.status)
    )
    counts = dict(counts_res.all())
    return {
        "items": [await admin_request_row(session, r, lang) for r in rows],
        "total": int(total or 0),
        "counts": {k: sum(int(counts.get(s, 0)) for s in v) for k, v in STAGE_STATUSES.items()},
    }


async def _office_request(session: AsyncSession, user: CurrentUser, request_id: uuid.UUID, lock: bool = False) -> Request:
    q = select(Request).options(*_req_load_opts()).where(Request.id == request_id)
    r = await session.scalar(q.with_for_update() if lock else q)
    if not r or r.status == RequestStatus.guardian_awaiting:
        raise err(404, "NOT_FOUND")
    if not _office_visible(user.role, r):
        raise err(403, "FORBIDDEN")
    return r


async def admin_get_request(session: AsyncSession, user: CurrentUser, request_id: uuid.UUID, lang: str) -> dict[str, Any]:
    r = await _office_request(session, user, request_id)
    stu = await user_basic(session, r.student_id)
    sub = await session.get(Subscription, r.subscription_id) if r.subscription_id else None
    seats = None
    if r.kind == RequestKind.change_line and r.target_line_id:
        t = await line_info(session, r.target_line_id)
        seats = max(int(t.total_seats) - await seats_taken(session, r.target_line_id), 0) if t else None
    handled_name = (await user_basic(session, r.handled_by))["name"] if r.handled_by else None
    out = await request_out(session, r, lang)
    out.update(
        {
            "stage": _stage(r),
            "student": {
                "student_id": str(r.student_id),
                **stu,
                "subscription_status": sub.status.value if sub else None,
            },
            "allowed_actions": _allowed_actions(r),
            "target_seats_available": seats,
            "reply_language": r.language,
            "suggested_replies": SUGGESTED_REPLIES.get(r.language, SUGGESTED_REPLIES["ar"]),
            "guardian_has_account": r.guardian_user_id is not None if r.kind == RequestKind.change_line else None,
            "handled_by_name": handled_name,
        }
    )
    return out


async def admin_act_on_request(
    session: AsyncSession, user: CurrentUser, request_id: uuid.UUID, body: RequestActionIn, lang: str
) -> dict[str, Any]:
    r = await _office_request(session, user, request_id, lock=True)
    if body.action not in _allowed_actions(r):
        if r.status in (RequestStatus.approved, RequestStatus.rejected, RequestStatus.resolved):
            raise err(409, "REQUEST_CLOSED")
        raise err(422, "ACTION_NOT_ALLOWED")
    actor = RequestActor.finance if user.role == "finance" else RequestActor.transport_office
    note = (body.note or "").strip() or None
    if body.action in ("reject", "resolve") and (not note or len(note) < 5):
        raise err(422, "NOTE_REQUIRED")

    if body.action == "open":
        new_status = RequestStatus.in_review
    elif body.action == "reject":
        new_status = RequestStatus.rejected
    elif body.action == "resolve":
        new_status = RequestStatus.resolved
    else:
        new_status = RequestStatus.approved
        sub = await session.get(Subscription, r.subscription_id) if r.subscription_id else None
        if r.kind == RequestKind.change_line and r.target_line_id:
            tgt = await line_info(session, r.target_line_id, lock=True)
            if not tgt or await seats_taken(session, r.target_line_id) >= int(tgt.total_seats):
                raise err(409, "SEAT_UNAVAILABLE")
        elif r.kind == RequestKind.refund and sub:
            paid = await paid_piasters(session, sub)
            if r.refund_reason == RefundReason.standard:
                r.approved_refund_piasters = r.estimated_refund_piasters
            else:
                if body.refund_piasters is None or not (0 <= body.refund_piasters <= paid):
                    raise err(422, "REFUND_AMOUNT_INVALID")
                r.approved_refund_piasters = body.refund_piasters
            sub.status, sub.cancelled_at = SubscriptionStatus.cancelled, utcnow()

    r.handled_by, r.handled_at = user.id, utcnow()
    _add_event(r, new_status, actor, user.id, note)
    if new_status == RequestStatus.approved and r.kind == RequestKind.change_line:
        await apply_line_change(session, r)

    audit_action = "request_opened" if new_status == RequestStatus.in_review else f"request_{new_status.value}"
    await record_audit(session, user.id, audit_action, "requests", r.reference, note or "")
    await session.commit()
    emit_event("notification.new", {"user_id": str(r.student_id), "kind": "request_update", "request_id": str(r.id)})
    return await admin_get_request(session, user, request_id, lang)


async def apply_line_change(session: AsyncSession, r: Request) -> None:
    if (
        r.duration == LineChangeDuration.permanent
        and r.applied_at is None
        and r.starts_on is not None
        and r.starts_on <= cairo_today()
        and r.subscription_id
        and r.target_line_id
        and r.target_stop_id
    ):
        sub = await session.get(Subscription, r.subscription_id)
        if sub:
            sub.line_id, sub.stop_id, r.applied_at = r.target_line_id, r.target_stop_id, utcnow()


async def apply_due_line_changes(session: AsyncSession) -> int:
    n = 0
    res = await session.scalars(
        select(Request).where(
            Request.kind == RequestKind.change_line,
            Request.status == RequestStatus.approved,
            Request.duration == LineChangeDuration.permanent,
            Request.applied_at.is_(None),
        )
    )
    for r in res.all():
        before = r.applied_at
        await apply_line_change(session, r)
        if r.applied_at != before:
            n += 1
    await session.commit()
    return n


# =============================================================================
# 6. Router
# =============================================================================
router = APIRouter(tags=["subscriptions"])
Db = Depends(get_db_session)
student_only = require_roles("student")
parent_only = require_roles("parent")
booking_admin = require_roles("transport_admin", "super_admin")
finance_office = require_roles("finance", "super_admin")
requests_office = require_roles("finance", "transport_admin", "super_admin")


@router.get("/booking-window")
async def api_get_booking_window(
    session: AsyncSession = Db,
    user: CurrentUser = Depends(get_current_user),
):
    include_hist = user.role in ("transport_admin", "super_admin")
    return await get_booking_window(session, include_history=include_hist)


@router.put("/admin/booking-window")
async def api_put_booking_window(
    body: BookingWindowIn,
    session: AsyncSession = Db,
    user: CurrentUser = Depends(booking_admin),
    key: Optional[str] = Depends(idempotency_key),
):
    return await run_idempotent(
        session,
        user.id,
        key,
        "PUT /admin/booking-window",
        lambda: update_booking_window(session, user, body),
    )


@router.get("/subscriptions/me")
async def api_get_my_subscription(
    session: AsyncSession = Db,
    lang: str = Depends(get_lang),
    user: CurrentUser = Depends(student_only),
):
    return await my_subscription(session, user.id, lang)


@router.post("/subscriptions", status_code=201)
async def api_post_subscription(
    body: SubscribeIn,
    session: AsyncSession = Db,
    lang: str = Depends(get_lang),
    user: CurrentUser = Depends(student_only),
    key: Optional[str] = Depends(idempotency_key),
):
    return await run_idempotent(
        session,
        user.id,
        key,
        "POST /subscriptions",
        lambda: create_subscription(session, user.id, body, lang),
    )


@router.post("/subscriptions/{sub_id}/cancel")
async def api_post_cancel_subscription(
    sub_id: uuid.UUID,
    session: AsyncSession = Db,
    lang: str = Depends(get_lang),
    user: CurrentUser = Depends(student_only),
    key: Optional[str] = Depends(idempotency_key),
):
    return await run_idempotent(
        session,
        user.id,
        key,
        f"POST /subscriptions/{sub_id}/cancel",
        lambda: cancel_subscription(session, user.id, sub_id, lang),
    )


@router.get("/payments/instructions")
async def api_get_payment_instructions(
    session: AsyncSession = Db,
    user: CurrentUser = Depends(student_only),
):
    return await payment_instructions(session, user.id)


@router.get("/payments/me")
async def api_get_my_payments(
    session: AsyncSession = Db,
    user: CurrentUser = Depends(student_only),
):
    return await my_payments(session, user.id)


@router.post("/payments/receipt", status_code=201)
async def api_post_receipt(
    body: ReceiptIn,
    session: AsyncSession = Db,
    user: CurrentUser = Depends(student_only),
    key: Optional[str] = Depends(idempotency_key),
):
    return await run_idempotent(
        session,
        user.id,
        key,
        "POST /payments/receipt",
        lambda: submit_receipt(session, user.id, body),
    )


@router.get("/card/me")
async def api_get_my_card(
    session: AsyncSession = Db,
    lang: str = Depends(get_lang),
    user: CurrentUser = Depends(student_only),
):
    return await my_card(session, user.id, lang)


@router.get("/requests/me")
async def api_get_my_requests(
    kind: Optional[str] = None,
    session: AsyncSession = Db,
    lang: str = Depends(get_lang),
    user: CurrentUser = Depends(student_only),
):
    return await my_requests(session, user.id, kind, lang)


@router.get("/requests/refund-policy")
async def api_get_refund_policy(
    session: AsyncSession = Db,
    user: CurrentUser = Depends(student_only),
):
    return await refund_policy(session, user.id)


@router.get("/requests/{request_id}")
async def api_get_request(
    request_id: uuid.UUID,
    session: AsyncSession = Db,
    lang: str = Depends(get_lang),
    user: CurrentUser = Depends(student_only),
):
    return await get_my_request(session, user.id, request_id, lang)


@router.post("/requests/line-change", status_code=201)
async def api_post_line_change(
    body: LineChangeIn,
    session: AsyncSession = Db,
    lang: str = Depends(get_lang),
    user: CurrentUser = Depends(student_only),
    key: Optional[str] = Depends(idempotency_key),
):
    return await run_idempotent(
        session,
        user.id,
        key,
        "POST /requests/line-change",
        lambda: create_line_change(session, user, body, lang),
    )


@router.post("/requests/refund", status_code=201)
async def api_post_refund(
    body: RefundIn,
    session: AsyncSession = Db,
    lang: str = Depends(get_lang),
    user: CurrentUser = Depends(student_only),
    key: Optional[str] = Depends(idempotency_key),
):
    return await run_idempotent(
        session,
        user.id,
        key,
        "POST /requests/refund",
        lambda: create_refund(session, user, body, lang),
    )


@router.post("/requests/complaint", status_code=201)
async def api_post_complaint(
    body: ComplaintIn,
    session: AsyncSession = Db,
    lang: str = Depends(get_lang),
    user: CurrentUser = Depends(student_only),
    key: Optional[str] = Depends(idempotency_key),
):
    return await run_idempotent(
        session,
        user.id,
        key,
        "POST /requests/complaint",
        lambda: create_complaint(session, user, body, lang),
    )


@router.post("/requests/model-permit", status_code=201)
async def api_post_model_permit(
    body: ModelPermitIn,
    session: AsyncSession = Db,
    lang: str = Depends(get_lang),
    user: CurrentUser = Depends(student_only),
    key: Optional[str] = Depends(idempotency_key),
):
    return await run_idempotent(
        session,
        user.id,
        key,
        "POST /requests/model-permit",
        lambda: create_model_permit(session, user, body, lang),
    )


@router.post("/requests/{request_id}/withdraw")
async def api_post_withdraw(
    request_id: uuid.UUID,
    session: AsyncSession = Db,
    lang: str = Depends(get_lang),
    user: CurrentUser = Depends(student_only),
    key: Optional[str] = Depends(idempotency_key),
):
    return await run_idempotent(
        session,
        user.id,
        key,
        f"POST /requests/{request_id}/withdraw",
        lambda: withdraw_request(session, user.id, request_id, lang),
    )


@router.get("/parent/children")
async def api_get_parent_children(
    session: AsyncSession = Db,
    lang: str = Depends(get_lang),
    user: CurrentUser = Depends(parent_only),
):
    return await parent_children(session, user.id, lang)


@router.get("/parent/approvals")
async def api_get_parent_approvals(
    session: AsyncSession = Db,
    lang: str = Depends(get_lang),
    user: CurrentUser = Depends(parent_only),
):
    return await parent_approvals(session, user.id, lang)


@router.post("/parent/approvals/{request_id}/approve")
async def api_post_parent_approve(
    request_id: uuid.UUID,
    body: GuardianDecisionIn = GuardianDecisionIn(),
    session: AsyncSession = Db,
    lang: str = Depends(get_lang),
    user: CurrentUser = Depends(parent_only),
    key: Optional[str] = Depends(idempotency_key),
):
    return await run_idempotent(
        session,
        user.id,
        key,
        f"POST /parent/approvals/{request_id}/approve",
        lambda: parent_decide(session, user, request_id, True, body, lang),
    )


@router.post("/parent/approvals/{request_id}/refuse")
async def api_post_parent_refuse(
    request_id: uuid.UUID,
    body: GuardianDecisionIn = GuardianDecisionIn(),
    session: AsyncSession = Db,
    lang: str = Depends(get_lang),
    user: CurrentUser = Depends(parent_only),
    key: Optional[str] = Depends(idempotency_key),
):
    return await run_idempotent(
        session,
        user.id,
        key,
        f"POST /parent/approvals/{request_id}/refuse",
        lambda: parent_decide(session, user, request_id, False, body, lang),
    )


@router.get("/admin/payments")
async def api_get_admin_payments(
    status: Optional[str] = None,
    q: Optional[str] = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    session: AsyncSession = Db,
    user: CurrentUser = Depends(finance_office),
):
    return await admin_list_payments(session, status, q, page, page_size)


@router.get("/admin/payments/{payment_id}")
async def api_get_admin_payment(
    payment_id: uuid.UUID,
    session: AsyncSession = Db,
    lang: str = Depends(get_lang),
    user: CurrentUser = Depends(finance_office),
):
    return await admin_get_payment(session, payment_id, lang)


@router.patch("/admin/payments/{payment_id}")
async def api_patch_admin_payment(
    payment_id: uuid.UUID,
    body: PaymentDecisionIn,
    session: AsyncSession = Db,
    user: CurrentUser = Depends(finance_office),
):
    return await admin_decide_payment(session, user, payment_id, body)


@router.get("/admin/bookings/awaiting-payment")
async def api_get_awaiting_booking(
    identifier: str,
    session: AsyncSession = Db,
    lang: str = Depends(get_lang),
    user: CurrentUser = Depends(finance_office),
):
    return await admin_awaiting_booking(session, identifier, lang)


@router.post("/admin/payments/office", status_code=201)
async def api_post_office_payment(
    body: OfficePaymentIn,
    session: AsyncSession = Db,
    user: CurrentUser = Depends(finance_office),
):
    return await admin_office_payment(session, user, body)


@router.get("/admin/requests")
async def api_get_admin_requests(
    kind: list[str] = Query(default=[]),
    stage: Optional[str] = None,
    q: Optional[str] = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    session: AsyncSession = Db,
    lang: str = Depends(get_lang),
    user: CurrentUser = Depends(requests_office),
):
    return await admin_list_requests(session, user, kind, stage, q, page, page_size, lang)


@router.get("/admin/requests/{request_id}")
async def api_get_admin_request(
    request_id: uuid.UUID,
    session: AsyncSession = Db,
    lang: str = Depends(get_lang),
    user: CurrentUser = Depends(requests_office),
):
    return await admin_get_request(session, user, request_id, lang)


@router.patch("/admin/requests/{request_id}")
async def api_patch_admin_request(
    request_id: uuid.UUID,
    body: RequestActionIn,
    session: AsyncSession = Db,
    lang: str = Depends(get_lang),
    user: CurrentUser = Depends(requests_office),
):
    return await admin_act_on_request(session, user, request_id, body, lang)
