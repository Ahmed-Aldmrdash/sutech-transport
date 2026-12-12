"""
==============================================================================
Ahmed Shafiq's Updated Backend Module (Async SQLAlchemy 2.0 + FastAPI)
Aligned with OpenAPI 3.1.0 & Integration Review Fixes:
  1. Subscriptions & Booking Window (reserved, payment_review, active, expired, cancelled)
  2. Payments & Receipts (Strict OpenAPI response shapes)
  3. Digital Card (Ed25519 Signed QR + Suspension/Ban check on scan)
  4. Student & Parent Requests (awaiting_guardian, nested `details`, full model_permit)
  5. Violations (Updated shapes & rules)
  6. Discipline System (Warnings, Suspensions, Bans + 4 Endpoints)
  7. File Serving Endpoint (GET /files/{storage_key})
==============================================================================
"""
import asyncio
import base64
import binascii
import enum
import json
import logging
import mimetypes
import os
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Callable, Literal, Optional
from zoneinfo import ZoneInfo

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi import APIRouter, Depends, Header, HTTPException, Query
from fastapi.encoders import jsonable_encoder
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, field_validator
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
    and_,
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
# 1. CONSTANTS & HELPERS
# =============================================================================
CAIRO = ZoneInfo("Africa/Cairo")
UTC = timezone.utc

HOLD_DURATION = timedelta(hours=24)
LIVE_SUB_STATUSES = ("reserved", "payment_review", "active")
OPEN_REQUEST_STATUSES = ("awaiting_guardian", "submitted", "in_review")

MAX_FILE_BYTES = 5 * 1024 * 1024  # 5 MB Max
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
    "bank": {
        "bank_name": "National Bank of Egypt (NBE)",
        "account_name": "SUtech Transportation Account",
        "account_number": "10000000000001",
        "iban": "EG3800030001000000000000001",
        "swift_code": "NBEGEGCX",
        "currency": "EGP",
    },
    "cashier_room": "045A",
    "transport_room": "039A",
    "office_hours_ar": "الأحد - الخميس (09:00 ص - 03:00 م)",
    "office_hours_en": "Sunday - Thursday (09:00 AM - 03:00 PM)",
    "receipt_max_bytes": MAX_FILE_BYTES,
    "receipt_content_types": ["image/jpeg", "image/png", "application/pdf"],
}


def utcnow() -> datetime:
    return datetime.now(UTC)


def cairo_today() -> date:
    return datetime.now(CAIRO).date()


def err(status: int, code: str, message: str = "") -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "message": message or code})


def pg_enum(py_enum: type[enum.Enum], name: str) -> Enum:
    return Enum(py_enum, name=name, values_callable=lambda e: [m.value for m in e])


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
        await write_audit(session, actor_id=actor_id, action=action, area=area, target=target, detail=detail)
    except ImportError:
        log.info("audit actor=%s action=%s area=%s target=%s detail=%s", actor_id, action, area, target, detail)


# =============================================================================
# 2. DATABASE MODELS (Async SQLAlchemy 2.0)
# =============================================================================
class SubscriptionStatus(str, enum.Enum):
    reserved = "reserved"
    payment_review = "payment_review"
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
    line_change = "line_change"
    refund = "refund"
    complaint = "complaint"
    model_permit = "model_permit"


class RequestStatus(str, enum.Enum):
    awaiting_guardian = "awaiting_guardian"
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
    safety = "safety"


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


class ModelPermitPurpose(str, enum.Enum):
    display = "display"
    transport = "transport"
    storage = "storage"
    other = "other"


class GuardianDecision(str, enum.Enum):
    approved = "approved"
    refused = "refused"


class ViolationStatus(str, enum.Enum):
    submitted = "submitted"
    under_review = "under_review"
    closed = "closed"


class ViolationOutcome(str, enum.Enum):
    warning = "warning"
    investigation = "investigation"
    dismissed = "dismissed"


class DisciplineType(str, enum.Enum):
    warning = "warning"
    suspension = "suspension"
    ban = "ban"


class Term(Base):
    __tablename__ = "terms"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    starts_on: Mapped[date] = mapped_column(Date, nullable=False)
    ends_on: Mapped[date] = mapped_column(Date, nullable=False)
    is_current: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class BookingWindow(Base):
    __tablename__ = "booking_windows"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    term_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("terms.id"), nullable=False, unique=True)
    opens_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    closes_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    history: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

    term: Mapped["Term"] = relationship()


class Subscription(Base):
    __tablename__ = "subscriptions"
    __table_args__ = (
        Index(
            "uq_subscriptions_one_live_per_user_term",
            "user_id",
            "term_id",
            unique=True,
            postgresql_where=text("status IN ('reserved','payment_review','active')"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    term_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("terms.id"), nullable=False, index=True)
    route_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    stop_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    status: Mapped[SubscriptionStatus] = mapped_column(
        pg_enum(SubscriptionStatus, "subscription_status"),
        nullable=False,
        default=SubscriptionStatus.reserved,
        index=True,
    )
    price_piasters: Mapped[int] = mapped_column(BigInteger, nullable=False)
    reserved_until: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    start_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    end_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True, index=True)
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
    subscription_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("subscriptions.id"), nullable=False, index=True)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    method: Mapped[PaymentMethod] = mapped_column(pg_enum(PaymentMethod, "payment_method"), nullable=False)
    reference_number: Mapped[str] = mapped_column(String(100), nullable=False)
    amount_piasters: Mapped[int] = mapped_column(BigInteger, nullable=False)
    paid_on: Mapped[date] = mapped_column(Date, nullable=False)
    payer_name: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[PaymentStatus] = mapped_column(
        pg_enum(PaymentStatus, "payment_status"), nullable=False, default=PaymentStatus.pending_review, index=True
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
    value: Mapped[dict] = mapped_column(JSONB, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)


request_reference_seq = Sequence("request_reference_seq", metadata=Base.metadata)


class Request(Base):
    __tablename__ = "requests"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    reference: Mapped[str] = mapped_column(String(30), nullable=False, unique=True)
    kind: Mapped[RequestKind] = mapped_column(pg_enum(RequestKind, "request_kind"), nullable=False, index=True)
    status: Mapped[RequestStatus] = mapped_column(pg_enum(RequestStatus, "request_status"), nullable=False, index=True)
    student_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    subscription_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("subscriptions.id"), nullable=True, index=True)
    language: Mapped[str] = mapped_column(String(2), nullable=False, default="ar")
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    # Line Change fields
    target_route_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    target_stop_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    duration: Mapped[Optional[LineChangeDuration]] = mapped_column(pg_enum(LineChangeDuration, "line_change_duration"), nullable=True)
    starts_on: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    ends_on: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    applied_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    student_phone: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    guardian_name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    guardian_phone: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    guardian_consent: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)
    guardian_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    guardian_decision: Mapped[Optional[GuardianDecision]] = mapped_column(pg_enum(GuardianDecision, "guardian_decision"), nullable=True)
    guardian_decided_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    # Refund fields
    refund_reason: Mapped[Optional[RefundReason]] = mapped_column(pg_enum(RefundReason, "refund_reason"), nullable=True)
    deduction_percent: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    estimated_refund_piasters: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    approved_refund_piasters: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)

    # Complaint & Model Permit fields
    category: Mapped[Optional[ComplaintCategory]] = mapped_column(pg_enum(ComplaintCategory, "complaint_category"), nullable=True)
    route_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    happened_on: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    model_material: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    model_dimensions: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    model_purpose: Mapped[Optional[ModelPermitPurpose]] = mapped_column(pg_enum(ModelPermitPurpose, "model_permit_purpose"), nullable=True)
    model_purpose_other: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    model_destination: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    entry_time: Mapped[Optional[str]] = mapped_column(String(10), nullable=True)
    exit_time: Mapped[Optional[str]] = mapped_column(String(10), nullable=True)
    supervisor_name: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)

    # Office handling
    handled_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    handled_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

    events: Mapped[list["RequestEvent"]] = relationship(back_populates="request", order_by="RequestEvent.at", cascade="all, delete-orphan")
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


class Violation(Base):
    __tablename__ = "violations"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    trip_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    route_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    student_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    reported_by_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    rule: Mapped[str] = mapped_column(String(60), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[ViolationStatus] = mapped_column(
        pg_enum(ViolationStatus, "violation_status"), nullable=False, default=ViolationStatus.submitted, index=True
    )
    outcome: Mapped[Optional[ViolationOutcome]] = mapped_column(pg_enum(ViolationOutcome, "violation_outcome"), nullable=True)
    decision_note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    opened_by_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True)
    closed_by_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True)
    closed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    photo_name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    photo_storage_key: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, index=True)


class StudentDiscipline(Base):
    __tablename__ = "student_disciplines"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    student_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    kind: Mapped[DisciplineType] = mapped_column(pg_enum(DisciplineType, "discipline_type"), nullable=False, index=True)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    violation_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("violations.id"), nullable=True)
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    ends_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    issued_by_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    lifted_by_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True)
    lifted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    lift_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, index=True)


class SubsIdempotencyKey(Base):
    __tablename__ = "subs_idempotency_keys"
    __table_args__ = (UniqueConstraint("user_id", "key", "endpoint", name="uq_subs_idem_user_key_endpoint"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    key: Mapped[str] = mapped_column(String(100), nullable=False)
    endpoint: Mapped[str] = mapped_column(String(120), nullable=False)
    response_body: Mapped[dict] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


# =============================================================================
# 3. PYDANTIC SCHEMAS (Aligned with OpenAPI 3.1.0)
# =============================================================================
class SubscribeIn(BaseModel):
    line_id: uuid.UUID
    stop_id: uuid.UUID


class BookingWindowUpdateIn(BaseModel):
    action: str = Field(pattern="^(open|extend|close)$")
    opens_at: Optional[datetime] = None
    closes_at: Optional[datetime] = None
    note: Optional[str] = Field(default=None, max_length=500)

    @field_validator("opens_at", "closes_at")
    @classmethod
    def _tz(cls, v):
        # Times sent without a timezone are Cairo local time
        return v.replace(tzinfo=CAIRO) if v and v.tzinfo is None else v


class ReceiptFileIn(BaseModel):
    file_name: str = Field(min_length=1, max_length=200)
    content_type: str
    data_base64: str = Field(min_length=1)


class ReceiptIn(BaseModel):
    subscription_id: uuid.UUID
    method: PaymentMethod
    reference_number: str = Field(min_length=3, max_length=40)
    amount_piasters: int = Field(gt=0)
    paid_on: date
    payer_name: str = Field(min_length=3, max_length=100)
    receipt: ReceiptFileIn


class LineChangeIn(BaseModel):
    guardian_name: str = Field(min_length=3, max_length=100)
    guardian_phone: str = Field(pattern=r"^01[0125]\d{8}$")
    to_line_id: uuid.UUID
    to_stop_id: uuid.UUID
    duration: LineChangeDuration
    starts_on: date
    ends_on: Optional[date] = None
    reason: str = Field(min_length=10, max_length=1000)
    student_phone: str = Field(pattern=r"^01[0125]\d{8}$")


class RefundIn(BaseModel):
    guardian_name: str = Field(min_length=3, max_length=100)
    guardian_phone: str = Field(pattern=r"^01[0125]\d{8}$")
    guardian_consent: bool
    subscription_id: uuid.UUID
    reason: RefundReason
    explanation: str = Field(min_length=10, max_length=1000)
    documents: list[ReceiptFileIn] = Field(default=[], max_length=3)


class ComplaintIn(BaseModel):
    category: ComplaintCategory
    line_id: Optional[uuid.UUID] = None
    happened_on: date
    description: str = Field(min_length=10, max_length=1000)
    attachments: list[ReceiptFileIn] = Field(default=[], max_length=3)


class ModelPermitIn(BaseModel):
    material: str = Field(min_length=2, max_length=100)
    dimensions: str = Field(min_length=2, max_length=100)
    purpose: ModelPermitPurpose
    purpose_other: Optional[str] = Field(default=None, min_length=2, max_length=100)
    destination: str = Field(min_length=2, max_length=100)
    entry_date: date
    entry_time: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    exit_date: date
    exit_time: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    supervisor_name: str = Field(min_length=3, max_length=100)
    declaration_accepted: bool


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


VIOLATION_RULES = (
    "unapproved_model", "photographing", "bullying", "cleanliness", "smoking", "noise", "unsafe_boarding",
    "refused_id", "bad_language", "not_subscribed", "distracting_driver", "damage", "seating", "other",
)
CREW_ROLES = ("driver", "supervisor")


class ViolationIn(BaseModel):
    trip_id: Optional[uuid.UUID] = None
    student_identifier: Optional[str] = None
    rule: Literal[VIOLATION_RULES]
    description: str = Field(min_length=10, max_length=500)
    photo: ReceiptFileIn


class ViolationActionIn(BaseModel):
    action: str = Field(pattern="^(open|close)$")
    outcome: Optional[ViolationOutcome] = None
    note: Optional[str] = Field(default=None, max_length=500)


class DisciplineCreateIn(BaseModel):
    kind: DisciplineType
    reason: str = Field(min_length=5, max_length=1000)
    violation_id: Optional[uuid.UUID] = None
    ends_at: Optional[datetime] = None

    @field_validator("ends_at")
    @classmethod
    def _tz(cls, v):
        return v.replace(tzinfo=CAIRO) if v and v.tzinfo is None else v


class DisciplineLiftIn(BaseModel):
    reason: str = Field(min_length=3, max_length=500)


# =============================================================================
# 4. AUTH & SHARED ASYNC SERVICE HELPERS
# =============================================================================
@dataclass
class CurrentUser:
    id: uuid.UUID
    role: str
    name: str = ""


try:
    from app.modules.auth.dependencies import get_current_user  # type: ignore
except ImportError:
    async def get_current_user() -> CurrentUser:
        raise err(401, "UNAUTHORIZED", "Authentication required")


def require_roles(*roles: str) -> Callable:
    async def dep(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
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
    coro_fn: Callable,
) -> dict:
    if not key:
        return await coro_fn()
    q = select(SubsIdempotencyKey).where(
        SubsIdempotencyKey.user_id == user_id,
        SubsIdempotencyKey.key == key,
        SubsIdempotencyKey.endpoint == endpoint,
    )
    found = await session.scalar(q)
    if found:
        return found.response_body
    result = jsonable_encoder(await coro_fn())
    try:
        session.add(SubsIdempotencyKey(user_id=user_id, key=key, endpoint=endpoint, response_body=result))
        await session.commit()
    except IntegrityError:
        await session.rollback()
        found = await session.scalar(q)
        if found:
            return found.response_body
    return result


# ---- Cross-module async queries --------------------------------------------------------
async def route_info(session: AsyncSession, route_id: uuid.UUID, lock: bool = False):
    sql = "SELECT id, code, name, name_ar, name_en, bus_type, capacity, price, is_active FROM routes WHERE id = :i"
    res = await session.execute(text(sql + (" FOR UPDATE" if lock else "")), {"i": route_id})
    return res.first()


async def stop_info(session: AsyncSession, stop_id: uuid.UUID, route_id: uuid.UUID):
    res = await session.execute(
        text("SELECT id, name, pickup_time FROM stops WHERE id = :s AND route_id = :r"),
        {"s": stop_id, "r": route_id},
    )
    return res.first()


def _line_obj(route, lang: str = "ar") -> Optional[dict]:
    if not route:
        return None
    name = (getattr(route, "name_en", None) if lang == "en" else getattr(route, "name_ar", None)) or route.name
    return {
        "line_id": str(route.id),
        "code": getattr(route, "code", None) or str(route.id)[:6].upper(),
        "name": name,
    }


def _stop_obj(stop, include_id: bool = True) -> Optional[dict]:
    if not stop:
        return None
    out = {
        "name": stop.name,
        "pickup_time": getattr(stop, "pickup_time", None),
    }
    if include_id:
        out["stop_id"] = str(stop.id)
    return out


async def seats_taken(session: AsyncSession, route_id: uuid.UUID) -> int:
    now = utcnow()
    q = select(func.count()).select_from(Subscription).where(
        Subscription.route_id == route_id,
        or_(
            Subscription.status.in_([SubscriptionStatus.active, SubscriptionStatus.payment_review]),
            (Subscription.status == SubscriptionStatus.reserved) & (Subscription.reserved_until > now),
        ),
    )
    return (await session.scalar(q)) or 0


async def user_profile(session: AsyncSession, user_id: uuid.UUID) -> dict:
    res = await session.execute(
        text("SELECT id, role, name, name_ar, identifier, faculty, faculty_ar, level, phone, photo_url FROM users WHERE id = :i"),
        {"i": user_id},
    )
    row = res.first()
    if not row:
        return {
            "id": str(user_id),
            "role": "student",
            "name": "",
            "identifier": "",
            "faculty": None,
            "level": None,
            "phone": None,
            "photo_url": None,
        }
    return {
        "id": str(row.id),
        "role": row.role,
        "name": row.name,
        "name_ar": getattr(row, "name_ar", None),
        "identifier": row.identifier,
        "faculty": getattr(row, "faculty", None),
        "faculty_ar": getattr(row, "faculty_ar", None),
        "level": getattr(row, "level", None),
        "phone": getattr(row, "phone", None),
        "photo_url": getattr(row, "photo_url", None),
    }


async def user_by_identifier(session: AsyncSession, identifier: str) -> Optional[uuid.UUID]:
    return await session.scalar(
        text("SELECT id FROM users WHERE identifier = :i LIMIT 1"), {"i": identifier.strip()}
    )


async def guardian_user_for(session: AsyncSession, student_id: uuid.UUID) -> Optional[uuid.UUID]:
    return await session.scalar(
        text("SELECT guardian_user_id FROM guardians WHERE student_id = :s LIMIT 1"), {"s": student_id}
    )


def decode_file(f: ReceiptFileIn, allowed: set[str]) -> bytes:
    if f.content_type not in allowed:
        raise err(422, "VALIDATION_ERROR", "Unsupported file type")
    try:
        data = base64.b64decode(f.data_base64, validate=True)
    except (binascii.Error, ValueError):
        raise err(422, "VALIDATION_ERROR", "File is not valid base64")
    if len(data) > MAX_FILE_BYTES:
        raise err(413, "RECEIPT_TOO_LARGE", "Maximum file size is 5MB")
    return data


def _write_file(key: str, data: bytes) -> None:
    os.makedirs(UPLOAD_DIR, exist_ok=True)
    with open(os.path.join(UPLOAD_DIR, key), "wb") as fh:
        fh.write(data)


async def store_file(data: bytes, content_type: str = "application/octet-stream") -> str:
    ext = mimetypes.guess_extension(content_type) or ""
    key = f"{uuid.uuid4().hex}{ext}"
    # Disk write runs in a worker thread so it does not block the event loop
    await asyncio.to_thread(_write_file, key, data)
    return key


def file_url(storage_key: Optional[str]) -> Optional[str]:
    return f"/api/v1/files/{storage_key}" if storage_key else None


# =============================================================================
# 5A. SUBSCRIPTIONS & BOOKING WINDOW SERVICE
# =============================================================================
async def expire_stale_holds(session: AsyncSession) -> None:
    res = await session.execute(
        text(
            "UPDATE subscriptions SET status = 'expired', updated_at = now() "
            "WHERE status = 'reserved' AND reserved_until < now()"
        )
    )
    if res.rowcount:
        await session.commit()


async def apply_due_permanent_line_changes(session: AsyncSession, user_id: Optional[uuid.UUID] = None) -> None:
    today = cairo_today()
    q = select(Request).where(
        Request.kind == RequestKind.line_change,
        Request.status == RequestStatus.approved,
        Request.duration == LineChangeDuration.permanent,
        Request.applied_at.is_(None),
        Request.starts_on <= today,
    )
    if user_id:
        q = q.where(Request.student_id == user_id)

    due_requests = (await session.scalars(q)).all()
    if not due_requests:
        return

    for r in due_requests:
        if r.subscription_id and r.target_route_id and r.target_stop_id:
            sub = await session.get(Subscription, r.subscription_id)
            if sub and sub.status == SubscriptionStatus.active:
                sub.route_id = r.target_route_id
                sub.stop_id = r.target_stop_id
        r.applied_at = utcnow()
    await session.commit()


async def current_term(session: AsyncSession) -> Term:
    term = await session.scalar(select(Term).where(Term.is_current.is_(True)).limit(1))
    if not term:
        raise err(409, "NO_CURRENT_TERM", "No current term is configured")
    return term


def _compute_window_status(win: Optional[BookingWindow]) -> str:
    if not win or not win.opens_at or not win.closes_at:
        return "not_open"
    now = utcnow()
    if win.opens_at <= now <= win.closes_at:
        return "open"
    return "closed"


async def get_booking_window(session: AsyncSession, is_admin: bool = False) -> dict:
    term = await current_term(session)
    win = await session.scalar(select(BookingWindow).where(BookingWindow.term_id == term.id))
    status = _compute_window_status(win)
    return {
        "term_name": term.name,
        "status": status,
        "opens_at": win.opens_at if win else None,
        "closes_at": win.closes_at if win else None,
        "history": (win.history if (win and is_admin) else []),
    }


async def update_booking_window(session: AsyncSession, user: CurrentUser, body: BookingWindowUpdateIn) -> dict:
    term = await current_term(session)
    win = await session.scalar(select(BookingWindow).where(BookingWindow.term_id == term.id).with_for_update())
    now = utcnow()
    if not win:
        win = BookingWindow(term_id=term.id, history=[])
        session.add(win)

    if body.action == "open":
        opens = body.opens_at or now
        if not body.closes_at or body.closes_at <= opens:
            raise err(422, "INVALID_WINDOW", "closes_at must be after opens_at")
        win.opens_at, win.closes_at = opens, body.closes_at
        audit_action = "booking_opened"
    elif body.action == "extend":
        if not win.closes_at:
            raise err(409, "NEVER_OPENED")
        if not body.closes_at or body.closes_at <= win.closes_at:
            raise err(422, "EXTEND_MUST_BE_LATER")
        win.closes_at = body.closes_at
        audit_action = "booking_extended"
    else:
        if _compute_window_status(win) != "open":
            raise err(409, "ALREADY_CLOSED")
        win.closes_at = now
        audit_action = "booking_closed"

    entry = {
        "action": body.action,
        "opens_at": win.opens_at.isoformat() if win.opens_at else None,
        "closes_at": win.closes_at.isoformat() if win.closes_at else None,
        "by_name": user.name,
        "note": body.note,
        "at": now.isoformat(),
    }
    win.history = [entry, *(win.history or [])]
    await record_audit(session, user.id, audit_action, "booking", term.name, body.note or "")
    await session.commit()
    return await get_booking_window(session, is_admin=True)


def payment_out(p: Payment) -> dict:
    return {
        "payment_id": str(p.id),
        "subscription_id": str(p.subscription_id),
        "method": p.method.value,
        "reference_number": p.reference_number,
        "amount_piasters": p.amount_piasters,
        "paid_on": p.paid_on,
        "payer_name": p.payer_name,
        "file_name": p.file_name,
        "submitted_at": p.created_at,
        "status": p.status.value,
        "rejection_reason": p.rejection_reason,
        "reviewed_at": p.reviewed_at,
    }


def _latest_payment_summary(p: Optional[Payment]) -> Optional[dict]:
    if not p:
        return None
    return {
        "payment_id": str(p.id),
        "status": p.status.value,
        "rejection_reason": p.rejection_reason,
        "submitted_at": p.created_at,
    }


async def subscription_out(session: AsyncSession, s: Subscription, lang: str = "ar") -> dict:
    route = await route_info(session, s.route_id)
    stop = await stop_info(session, s.stop_id, s.route_id)
    latest = s.payments[-1] if s.payments else None
    term_obj = (
        {
            "term_id": str(s.term.id),
            "name": s.term.name,
            "starts_on": s.term.starts_on,
            "ends_on": s.term.ends_on,
        }
        if s.term
        else None
    )
    return {
        "subscription_id": str(s.id),
        "status": s.status.value,
        "term": term_obj,
        "line": _line_obj(route, lang) or {"line_id": str(s.route_id), "code": "", "name": ""},
        "stop": _stop_obj(stop, include_id=True) or {"stop_id": str(s.stop_id), "name": "", "pickup_time": None},
        "price_piasters": s.price_piasters,
        "reserved_at": s.created_at,
        "hold_expires_at": s.reserved_until,
        "activated_at": s.activated_at,
        "latest_payment": _latest_payment_summary(latest),
    }


async def my_subscription(session: AsyncSession, user_id: uuid.UUID, lang: str = "ar") -> dict:
    await expire_stale_holds(session)
    await apply_due_permanent_line_changes(session, user_id)
    q = (
        select(Subscription)
        .options(selectinload(Subscription.term), selectinload(Subscription.payments))
        .where(Subscription.user_id == user_id)
        .order_by(Subscription.created_at.desc())
        .limit(1)
    )
    s = await session.scalar(q)
    return {"subscription": await subscription_out(session, s, lang) if s else None}


async def create_subscription(session: AsyncSession, user_id: uuid.UUID, body: SubscribeIn, lang: str = "ar") -> dict:
    await expire_stale_holds(session)
    term = await current_term(session)
    win = await session.scalar(select(BookingWindow).where(BookingWindow.term_id == term.id))
    if win and _compute_window_status(win) != "open":
        raise err(409, "BOOKING_CLOSED", "Booking window is currently closed")

    route = await route_info(session, body.line_id, lock=True)
    if not route or not route.is_active:
        raise err(404, "LINE_NOT_FOUND", "Line not found or inactive")
    if not await stop_info(session, body.stop_id, body.line_id):
        raise err(422, "STOP_NOT_ON_LINE", "Stop does not belong to this line")

    existing = await session.scalar(
        select(Subscription.id).where(
            Subscription.user_id == user_id,
            Subscription.term_id == term.id,
            Subscription.status.in_(LIVE_SUB_STATUSES),
        )
    )
    if existing:
        raise err(409, "ALREADY_SUBSCRIBED")

    taken = await seats_taken(session, body.line_id)
    if route.capacity - taken <= 0:
        raise err(409, "SEAT_UNAVAILABLE", "No seats available on this line")

    s = Subscription(
        user_id=user_id,
        term_id=term.id,
        route_id=body.line_id,
        stop_id=body.stop_id,
        status=SubscriptionStatus.reserved,
        price_piasters=route.price,
        reserved_until=utcnow() + HOLD_DURATION,
        start_date=term.starts_on,
        end_date=term.ends_on,
    )
    session.add(s)
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise err(409, "ALREADY_SUBSCRIBED")

    q = select(Subscription).options(selectinload(Subscription.term), selectinload(Subscription.payments)).where(Subscription.id == s.id)
    s_loaded = await session.scalar(q)
    return await subscription_out(session, s_loaded, lang)


async def cancel_subscription(session: AsyncSession, user_id: uuid.UUID, sub_id: uuid.UUID, lang: str = "ar") -> dict:
    await expire_stale_holds(session)
    q = select(Subscription).options(selectinload(Subscription.term), selectinload(Subscription.payments)).where(Subscription.id == sub_id).with_for_update()
    s = await session.scalar(q)
    if not s or s.user_id != user_id:
        raise err(404, "NOT_FOUND")
    if s.status != SubscriptionStatus.reserved:
        raise err(409, "NOT_CANCELLABLE")
    s.status = SubscriptionStatus.cancelled
    s.cancelled_at = utcnow()
    await session.commit()
    return await subscription_out(session, s, lang)


async def active_subscription(session: AsyncSession, user_id: uuid.UUID) -> Optional[Subscription]:
    await apply_due_permanent_line_changes(session, user_id)
    q = (
        select(Subscription)
        .options(selectinload(Subscription.term))
        .where(Subscription.user_id == user_id, Subscription.status == SubscriptionStatus.active)
        .limit(1)
    )
    return await session.scalar(q)


async def get_effective_route(session: AsyncSession, user_id: uuid.UUID, on: Optional[date] = None):
    on = on or cairo_today()
    sub = await active_subscription(session, user_id)
    if not sub:
        return None
    temp = await session.scalar(
        select(Request)
        .where(
            Request.student_id == user_id,
            Request.kind == RequestKind.line_change,
            Request.status == RequestStatus.approved,
            Request.duration == LineChangeDuration.temporary,
            Request.starts_on <= on,
            Request.ends_on >= on,
        )
        .order_by(Request.handled_at.desc())
        .limit(1)
    )
    return (temp.target_route_id, temp.target_stop_id) if temp else (sub.route_id, sub.stop_id)


# =============================================================================
# 5B. PAYMENTS & RECEIPTS SERVICE
# =============================================================================
async def payment_instructions(session: AsyncSession, user_id: uuid.UUID, lang: str = "ar") -> dict:
    row = await session.get(PaymentSetting, "instructions")
    saved = row.value if row else {}
    sub = await session.scalar(
        select(Subscription)
        .where(
            Subscription.user_id == user_id,
            Subscription.status.in_([SubscriptionStatus.reserved, SubscriptionStatus.payment_review]),
        )
        .limit(1)
    )
    amount = sub.price_piasters if sub else 1500000
    bank_data = {**DEFAULT_PAYMENT_INSTRUCTIONS["bank"], **(saved.get("bank") or {})}
    office_hours = (
        saved.get("office_hours_en" if lang == "en" else "office_hours_ar")
        or DEFAULT_PAYMENT_INSTRUCTIONS["office_hours_en" if lang == "en" else "office_hours_ar"]
    )
    return {
        "amount_piasters": amount,
        "bank": bank_data,
        "cashier_room": saved.get("cashier_room", DEFAULT_PAYMENT_INSTRUCTIONS["cashier_room"]),
        "transport_room": saved.get("transport_room", DEFAULT_PAYMENT_INSTRUCTIONS["transport_room"]),
        "office_hours": office_hours,
        "receipt_max_bytes": DEFAULT_PAYMENT_INSTRUCTIONS["receipt_max_bytes"],
        "receipt_content_types": DEFAULT_PAYMENT_INSTRUCTIONS["receipt_content_types"],
    }


async def my_payments(session: AsyncSession, user_id: uuid.UUID) -> list[dict]:
    res = await session.scalars(
        select(Payment).where(Payment.user_id == user_id).order_by(Payment.created_at.asc())
    )
    return [payment_out(p) for p in res.all()]


async def submit_receipt(session: AsyncSession, user_id: uuid.UUID, body: ReceiptIn) -> dict:
    if body.method == PaymentMethod.card_at_office:
        raise err(422, "VALIDATION_ERROR", "Office card payments are recorded by Finance")
    await expire_stale_holds(session)
    sub = await session.scalar(
        select(Subscription).where(Subscription.id == body.subscription_id).with_for_update()
    )
    if not sub or sub.user_id != user_id:
        raise err(404, "NOT_FOUND")
    if sub.status == SubscriptionStatus.expired:
        raise err(409, "HOLD_EXPIRED")
    if sub.status != SubscriptionStatus.reserved:
        raise err(409, "NOT_AWAITING_PAYMENT")
    if body.amount_piasters < sub.price_piasters:
        raise err(422, "AMOUNT_MISMATCH")

    dup = await session.scalar(
        select(Payment.id).where(
            Payment.reference_number == body.reference_number,
            Payment.status != PaymentStatus.rejected,
        )
    )
    if dup:
        raise err(409, "RECEIPT_ALREADY_USED")

    data = decode_file(body.receipt, ALLOWED_RECEIPT_TYPES)
    p = Payment(
        subscription_id=sub.id,
        user_id=user_id,
        method=body.method,
        reference_number=body.reference_number,
        amount_piasters=body.amount_piasters,
        paid_on=body.paid_on,
        payer_name=body.payer_name,
        file_name=body.receipt.file_name,
        file_content_type=body.receipt.content_type,
        file_size_bytes=len(data),
        file_storage_key=await store_file(data, body.receipt.content_type),
    )
    session.add(p)
    sub.status = SubscriptionStatus.payment_review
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


async def admin_payment_out(session: AsyncSession, p: Payment, lang: str = "ar", detail: bool = False) -> dict:
    stu = await user_profile(session, p.user_id)
    reviewer = (await user_profile(session, p.reviewed_by))["name"] if p.reviewed_by else None
    sub = p.subscription or await session.get(Subscription, p.subscription_id)
    route = await route_info(session, sub.route_id) if sub else None
    stop = await stop_info(session, sub.stop_id, sub.route_id) if sub else None

    out = {
        **payment_out(p),
        "student": {
            "student_id": str(p.user_id),
            "name": stu["name"],
            "identifier": stu["identifier"],
            "phone": stu["phone"],
        },
        "line": _line_obj(route, lang),
        "stop_name": stop.name if stop else None,
        "price_piasters": sub.price_piasters if sub else p.amount_piasters,
        "subscription_status": sub.status.value if sub else None,
        "reviewed_by_name": reviewer,
        "file_content_type": p.file_content_type,
        "file_url": file_url(p.file_storage_key),
    }
    if detail and sub:
        others = [payment_out(o) for o in (sub.payments or []) if o.id != p.id]
        out["other_payments"] = others
    return out


async def admin_list_payments(
    session: AsyncSession, status: Optional[str], q: Optional[str], page: int, page_size: int, lang: str = "ar"
) -> dict:
    base = select(Payment).options(selectinload(Payment.subscription))
    if status:
        try:
            base = base.where(Payment.status == PaymentStatus(status))
        except ValueError:
            raise err(422, "VALIDATION_ERROR", "Unknown status")
    if q:
        ids = await _student_ids_matching(session, q)
        conds = [Payment.reference_number.ilike(f"%{q}%")]
        if ids:
            conds.append(Payment.user_id.in_(ids))
        base = base.where(or_(*conds))

    total = await session.scalar(select(func.count()).select_from(base.subquery()))
    pending_first = Payment.status != PaymentStatus.pending_review
    order_col = (
        func.coalesce(Payment.reviewed_at, Payment.created_at).asc()
        if not status or status == "pending_review"
        else Payment.reviewed_at.desc()
    )
    rows = (
        await session.scalars(base.order_by(pending_first, order_col).limit(page_size).offset((page - 1) * page_size))
    ).all()
    counts_res = await session.execute(select(Payment.status, func.count()).group_by(Payment.status))
    counts = dict(counts_res.all())
    items = [await admin_payment_out(session, p, lang) for p in rows]
    return {
        "items": items,
        "total": total,
        "counts": {s.value: counts.get(s, 0) for s in PaymentStatus},
    }


async def admin_get_payment(session: AsyncSession, payment_id: uuid.UUID, lang: str = "ar") -> dict:
    q = (
        select(Payment)
        .options(selectinload(Payment.subscription).selectinload(Subscription.payments))
        .where(Payment.id == payment_id)
    )
    p = await session.scalar(q)
    if not p:
        raise err(404, "NOT_FOUND")
    return await admin_payment_out(session, p, lang, detail=True)


async def admin_decide_payment(
    session: AsyncSession, user: CurrentUser, payment_id: uuid.UUID, body: PaymentDecisionIn, lang: str = "ar"
) -> dict:
    q = (
        select(Payment)
        .options(selectinload(Payment.subscription).selectinload(Subscription.payments))
        .where(Payment.id == payment_id)
        .with_for_update()
    )
    p = await session.scalar(q)
    if not p:
        raise err(404, "NOT_FOUND")
    if p.status != PaymentStatus.pending_review:
        raise err(409, "PAYMENT_ALREADY_REVIEWED")

    sub, now = p.subscription, utcnow()
    p.reviewed_by, p.reviewed_at = user.id, now
    if body.decision == "approve":
        p.status = PaymentStatus.approved
        sub.status = SubscriptionStatus.active
        sub.activated_at = now
        sub.reserved_until = None
        action, event = "payment_approved", "payment_approved"
    else:
        if not body.reason or len(body.reason.strip()) < 3:
            raise err(422, "REASON_REQUIRED")
        p.status = PaymentStatus.rejected
        p.rejection_reason = body.reason.strip()
        sub.status = SubscriptionStatus.reserved
        sub.reserved_until = now + HOLD_DURATION
        action, event = "payment_rejected", "payment_rejected"

    await record_audit(session, user.id, action, "payments", str(p.id), p.reference_number)
    await session.commit()
    await emit_event(session, "notification.new", {"user_id": str(p.user_id), "kind": event})
    return await admin_payment_out(session, p, lang)


async def admin_awaiting_booking(session: AsyncSession, identifier: str, lang: str = "ar") -> dict:
    await expire_stale_holds(session)
    sid = await user_by_identifier(session, identifier)
    if not sid:
        raise err(404, "STUDENT_NOT_FOUND")
    sub = await session.scalar(
        select(Subscription).where(Subscription.user_id == sid).order_by(Subscription.created_at.desc()).limit(1)
    )
    if sub and sub.status == SubscriptionStatus.expired:
        raise err(409, "HOLD_EXPIRED")
    if not sub or sub.status != SubscriptionStatus.reserved:
        raise err(409, "NOT_AWAITING_PAYMENT")
    stu = await user_profile(session, sid)
    route = await route_info(session, sub.route_id)
    stop = await stop_info(session, sub.stop_id, sub.route_id)
    return {
        "student": {"student_id": str(sid), "name": stu["name"], "identifier": stu["identifier"], "phone": stu["phone"] or ""},
        "subscription_id": str(sub.id),
        "subscription_status": sub.status.value,
        "line": _line_obj(route, lang) or {"line_id": str(sub.route_id), "code": "", "name": ""},
        "stop_name": stop.name if stop else "",
        "price_piasters": sub.price_piasters,
        "hold_expires_at": sub.reserved_until,
    }


async def admin_office_payment(session: AsyncSession, user: CurrentUser, body: OfficePaymentIn, lang: str = "ar") -> dict:
    await expire_stale_holds(session)
    q = (
        select(Subscription)
        .options(selectinload(Subscription.payments))
        .where(Subscription.id == body.subscription_id)
        .with_for_update()
    )
    sub = await session.scalar(q)
    if not sub:
        raise err(404, "NOT_FOUND")
    if sub.status == SubscriptionStatus.expired:
        raise err(409, "HOLD_EXPIRED")
    if sub.status != SubscriptionStatus.reserved:
        raise err(409, "NOT_AWAITING_PAYMENT")
    if body.amount_piasters < sub.price_piasters:
        raise err(422, "AMOUNT_MISMATCH")

    dup = await session.scalar(
        select(Payment.id).where(
            Payment.reference_number == body.reference_number,
            Payment.status != PaymentStatus.rejected,
        )
    )
    if dup:
        raise err(409, "RECEIPT_ALREADY_USED")

    now = utcnow()
    p = Payment(
        subscription_id=sub.id,
        user_id=sub.user_id,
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
    sub.status = SubscriptionStatus.active
    sub.activated_at = now
    sub.reserved_until = None
    await record_audit(session, user.id, "office_payment", "payments", str(sub.id), body.reference_number)
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise err(409, "RECEIPT_ALREADY_USED")
    await emit_event(session, "notification.new", {"user_id": str(sub.user_id), "kind": "payment_approved"})
    loaded = await session.scalar(
        select(Payment).options(selectinload(Payment.subscription)).where(Payment.id == p.id)
    )
    return await admin_payment_out(session, loaded, lang)


# =============================================================================
# 5C. DISCIPLINE SYSTEM (Warnings, Suspensions, Bans)
# =============================================================================
async def get_active_discipline(session: AsyncSession, student_id: uuid.UUID) -> Optional[StudentDiscipline]:
    now = utcnow()
    q = (
        select(StudentDiscipline)
        .where(
            StudentDiscipline.student_id == student_id,
            StudentDiscipline.lifted_at.is_(None),
            StudentDiscipline.kind.in_([DisciplineType.ban, DisciplineType.suspension]),
            or_(StudentDiscipline.ends_at.is_(None), StudentDiscipline.ends_at > now),
        )
        .order_by(StudentDiscipline.created_at.desc())
        .limit(1)
    )
    return await session.scalar(q)


async def assert_not_restricted(session: AsyncSession, student_id: uuid.UUID) -> None:
    """Call this from the trip scan endpoint for BOTH QR and manual scans."""
    restriction = await get_active_discipline(session, student_id)
    if not restriction:
        return
    if restriction.kind == DisciplineType.ban:
        raise err(403, "STUDENT_BANNED", "Student is permanently banned from university transport")
    raise err(403, "STUDENT_SUSPENDED", "Student transport access is temporarily suspended")


def _discipline_out(d: StudentDiscipline) -> dict:
    now = utcnow()
    is_active = (
        d.lifted_at is None
        and d.kind in (DisciplineType.ban, DisciplineType.suspension)
        and (d.ends_at is None or d.ends_at > now)
    )
    return {
        "discipline_id": str(d.id),
        "student_id": str(d.student_id),
        "kind": d.kind.value,
        "reason": d.reason,
        "violation_id": str(d.violation_id) if d.violation_id else None,
        "starts_at": d.starts_at,
        "ends_at": d.ends_at,
        "is_active": is_active,
        "lifted_at": d.lifted_at,
        "lift_reason": d.lift_reason,
        "created_at": d.created_at,
    }


async def student_disciplines(session: AsyncSession, student_id: uuid.UUID) -> dict:
    rows = (
        await session.scalars(
            select(StudentDiscipline)
            .where(StudentDiscipline.student_id == student_id)
            .order_by(StudentDiscipline.created_at.desc())
        )
    ).all()
    active = await get_active_discipline(session, student_id)
    return {
        "active_restriction": _discipline_out(active) if active else None,
        "items": [_discipline_out(d) for d in rows],
    }


async def issue_discipline(
    session: AsyncSession, actor: CurrentUser, student_id: uuid.UUID, body: DisciplineCreateIn
) -> dict:
    if body.kind == DisciplineType.suspension and not body.ends_at:
        raise err(422, "VALIDATION_ERROR", "ends_at is required for suspension")
    if body.kind == DisciplineType.suspension and body.ends_at <= utcnow():
        raise err(422, "INVALID_DATES", "ends_at must be in the future")

    d = StudentDiscipline(
        student_id=student_id,
        kind=body.kind,
        reason=body.reason,
        violation_id=body.violation_id,
        ends_at=body.ends_at if body.kind == DisciplineType.suspension else None,
        issued_by_id=actor.id,
    )
    session.add(d)
    await record_audit(session, actor.id, f"discipline_{body.kind.value}", "discipline", str(student_id), body.reason)
    await session.commit()
    await session.refresh(d)
    await emit_event(session, "notification.new", {"user_id": str(student_id), "kind": "discipline_issued"})
    return _discipline_out(d)


async def lift_discipline(
    session: AsyncSession, actor: CurrentUser, discipline_id: uuid.UUID, body: DisciplineLiftIn
) -> dict:
    d = await session.scalar(
        select(StudentDiscipline).where(StudentDiscipline.id == discipline_id).with_for_update()
    )
    if not d:
        raise err(404, "NOT_FOUND")
    if d.lifted_at is not None:
        raise err(409, "ALREADY_LIFTED")

    d.lifted_at = utcnow()
    d.lifted_by_id = actor.id
    d.lift_reason = body.reason
    await record_audit(session, actor.id, "discipline_lifted", "discipline", str(d.student_id), body.reason)
    await session.commit()
    await session.refresh(d)
    await emit_event(session, "notification.new", {"user_id": str(d.student_id), "kind": "discipline_lifted"})
    return _discipline_out(d)


# =============================================================================
# 5D. DIGITAL CARD (Ed25519-Signed QR, 30s TTL + Scan Discipline Enforcement)
# =============================================================================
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


def issue_card_token(user_id: uuid.UUID, sub_id: uuid.UUID, route_id: uuid.UUID) -> tuple[str, datetime]:
    now = utcnow()
    exp = now + CARD_TTL
    payload = json.dumps(
        {
            "v": 1,
            "sid": str(user_id),
            "sub": str(sub_id),
            "route": str(route_id),
            "iat": int(now.timestamp()),
            "exp": int(exp.timestamp()),
            "jti": uuid.uuid4().hex,
        },
        separators=(",", ":"),
    ).encode()
    sig = _signing_key().sign(payload)
    return f"{CARD_PREFIX}.{_b64u(payload)}.{_b64u(sig)}", exp


async def verify_card_token(session: AsyncSession, token: str) -> dict:
    try:
        prefix, p64, s64 = token.split(".")
        if prefix != CARD_PREFIX:
            raise ValueError
        payload = _b64u_decode(p64)
        _signing_key().public_key().verify(_b64u_decode(s64), payload)
        data = json.loads(payload)
        user_id, sub_id = uuid.UUID(data["sid"]), uuid.UUID(data["sub"])
        exp = int(data["exp"])
    except (ValueError, KeyError, InvalidSignature, binascii.Error, json.JSONDecodeError):
        raise err(400, "CARD_INVALID")

    if utcnow().timestamp() > exp:
        raise err(400, "CARD_EXPIRED")

    await assert_not_restricted(session, user_id)

    sub = await session.get(Subscription, sub_id)
    if not sub or sub.user_id != user_id or sub.status != SubscriptionStatus.active:
        raise err(400, "CARD_INVALID")
    if sub.end_date and sub.end_date < cairo_today():
        raise err(400, "CARD_EXPIRED")

    eff = await get_effective_route(session, user_id)
    effective_route_id = eff[0] if eff else sub.route_id
    return {"user_id": user_id, "subscription_id": sub_id, "route_id": effective_route_id}


async def my_card(session: AsyncSession, user_id: uuid.UUID, lang: str = "ar") -> dict:
    await expire_stale_holds(session)
    sub = await active_subscription(session, user_id)
    if not sub:
        raise err(403, "NOT_SUBSCRIBED")

    stu = await user_profile(session, user_id)
    eff = await get_effective_route(session, user_id)
    route_id, stop_id = eff or (sub.route_id, sub.stop_id)
    route = await route_info(session, route_id)
    stop = await stop_info(session, stop_id, route_id)
    token, exp = issue_card_token(user_id, sub.id, route_id)

    return {
        "card_id": f"CARD-{str(sub.id)[:8].upper()}",
        "student": {
            "name": stu["name"],
            "identifier": stu["identifier"],
            "faculty": stu["faculty"],
            "level": stu["level"],
            "photo_url": stu["photo_url"],
        },
        "line": _line_obj(route, lang) or {"line_id": str(route_id), "code": "", "name": ""},
        "stop": _stop_obj(stop, include_id=False) or {"name": "", "pickup_time": None},
        "term_name": sub.term.name if sub.term else "",
        "valid_until": sub.end_date,
        "qr": {"token": token, "expires_at": exp},
    }


# =============================================================================
# 5E. STUDENT & PARENT REQUESTS + OFFICE QUEUE (Nested `details` per OpenAPI)
# =============================================================================
def deduction_for(d: date) -> int:
    if d < REFUND_SCHEDULE[0]["from"]:
        return 0
    for row in REFUND_SCHEDULE:
        if row["to"] is None or d <= row["to"]:
            return row["deduction_percent"]
    return 100


async def paid_piasters(session: AsyncSession, sub: Subscription) -> int:
    val = await session.scalar(
        select(func.coalesce(func.sum(Payment.amount_piasters), 0)).where(
            Payment.subscription_id == sub.id, Payment.status == PaymentStatus.approved
        )
    )
    return val or 0


async def request_out(session: AsyncSession, r: Request, lang: str = "ar") -> dict:
    attachments = [
        {
            "attachment_id": str(a.id),
            "file_name": a.file_name,
            "content_type": a.content_type,
            "size_bytes": a.size_bytes,
            "url": file_url(a.storage_key),
        }
        for a in (r.attachments or [])
    ]

    if r.kind == RequestKind.line_change:
        sub = await session.get(Subscription, r.subscription_id) if r.subscription_id else None
        from_route = await route_info(session, sub.route_id) if sub else None
        to_route = await route_info(session, r.target_route_id) if r.target_route_id else None
        to_stop = await stop_info(session, r.target_stop_id, r.target_route_id) if (r.target_stop_id and r.target_route_id) else None
        details = {
            "from_line": _line_obj(from_route, lang) or {"line_id": "", "code": "", "name": ""},
            "to_line": _line_obj(to_route, lang) or {"line_id": str(r.target_route_id or ""), "code": "", "name": ""},
            "to_stop": {"stop_id": str(r.target_stop_id or ""), "name": to_stop.name if to_stop else ""},
            "duration": r.duration.value if r.duration else "permanent",
            "starts_on": r.starts_on,
            "ends_on": r.ends_on,
            "reason": r.description or "",
            "student_phone": r.student_phone or "",
            "guardian_name": r.guardian_name or "",
            "guardian_phone": r.guardian_phone or "",
        }
    elif r.kind == RequestKind.refund:
        sub = await session.get(Subscription, r.subscription_id) if r.subscription_id else None
        paid = await paid_piasters(session, sub) if sub else 0
        details = {
            "subscription_id": str(r.subscription_id) if r.subscription_id else "",
            "reason": r.refund_reason.value if r.refund_reason else "standard",
            "explanation": r.description or "",
            "paid_piasters": paid,
            "deduction_percent": r.deduction_percent or 0,
            "estimated_refund_piasters": r.estimated_refund_piasters,
            "approved_refund_piasters": r.approved_refund_piasters,
            "guardian_name": r.guardian_name or "",
            "guardian_phone": r.guardian_phone or "",
            "attachments": attachments,
        }
    elif r.kind == RequestKind.model_permit:
        stu = await user_profile(session, r.student_id)
        sub = await session.get(Subscription, r.subscription_id) if r.subscription_id else None
        route = await route_info(session, sub.route_id) if sub else None
        details = {
            "student_name": stu["name"],
            "university_id": stu["identifier"],
            "faculty": stu["faculty"],
            "level": stu["level"],
            "line": _line_obj(route, lang) or {"line_id": "", "code": "", "name": ""},
            "bus_type": getattr(route, "bus_type", None) or "large_bus",
            "driver_name": None,
            "driver_phone": None,
            "material": r.model_material or "",
            "dimensions": r.model_dimensions or "",
            "purpose": r.model_purpose.value if r.model_purpose else "display",
            "purpose_other": r.model_purpose_other,
            "destination": r.model_destination or "",
            "entry_date": r.starts_on,
            "entry_time": r.entry_time or "08:00",
            "exit_date": r.ends_on,
            "exit_time": r.exit_time or "16:00",
            "supervisor_name": r.supervisor_name or "",
        }
    else:  # complaint
        route = await route_info(session, r.route_id) if r.route_id else None
        details = {
            "category": r.category.value if r.category else "other",
            "line": _line_obj(route, lang),
            "happened_on": r.happened_on,
            "description": r.description or "",
            "attachments": attachments,
        }

    return {
        "request_id": str(r.id),
        "reference": r.reference,
        "status": r.status.value,
        "submitted_at": r.created_at,
        "updated_at": r.updated_at,
        "timeline": [
            {"status": e.status.value, "at": e.at, "by": e.by.value, "note": e.note}
            for e in (r.events or [])
        ],
        "kind": r.kind.value,
        "details": details,
    }


def _add_event(
    r: Request, status: RequestStatus, by: RequestActor, user_id: Optional[uuid.UUID], note: Optional[str] = None
) -> None:
    r.status = status
    r.events.append(RequestEvent(status=status, by=by, actor_user_id=user_id, note=note))


async def _next_reference(session: AsyncSession) -> str:
    n = await session.scalar(select(request_reference_seq.next_value()))
    return f"REQ-{datetime.now(CAIRO).year}-{int(n):04d}"


async def _assert_none_open(session: AsyncSession, student_id: uuid.UUID, kind: RequestKind) -> None:
    exists = await session.scalar(
        select(Request.id).where(
            Request.student_id == student_id,
            Request.kind == kind,
            Request.status.in_(OPEN_REQUEST_STATUSES),
        )
    )
    if exists:
        raise err(409, "REQUEST_ALREADY_OPEN")


async def _save_attachments(r: Request, files: list[ReceiptFileIn], allowed: set[str]) -> None:
    if len(files) > MAX_ATTACHMENTS:
        raise err(422, "VALIDATION_ERROR", f"At most {MAX_ATTACHMENTS} files allowed")
    for f in files:
        data = decode_file(f, allowed)
        r.attachments.append(
            RequestAttachment(
                file_name=f.file_name,
                content_type=f.content_type,
                size_bytes=len(data),
                storage_key=await store_file(data, f.content_type),
            )
        )


async def _reload_request(session: AsyncSession, req_id: uuid.UUID) -> Request:
    q = (
        select(Request)
        .options(selectinload(Request.events), selectinload(Request.attachments))
        .where(Request.id == req_id)
    )
    return await session.scalar(q)


async def _commit_new_request(session: AsyncSession, r: Request, lang: str) -> dict:
    session.add(r)
    await session.commit()
    await emit_event(
        session,
        "notification.new",
        {"user_id": str(r.student_id), "kind": "request_update", "request_id": str(r.id)},
    )
    loaded = await _reload_request(session, r.id)
    return await request_out(session, loaded, lang)


async def refund_policy(session: AsyncSession, student_id: uuid.UUID) -> dict:
    today = cairo_today()
    term = await current_term(session)
    sub = await active_subscription(session, student_id)
    paid = await paid_piasters(session, sub) if sub else None
    ded = deduction_for(today)
    return {
        "term_name": term.name,
        "windows": [{"from": s["from"], "to": s["to"], "deduction_percent": s["deduction_percent"]} for s in REFUND_SCHEDULE],
        "today_deduction_percent": ded,
        "paid_piasters": paid,
        "subscription_id": str(sub.id) if sub else None,
        "payout_days": PAYOUT_DAYS,
        "processing_days": PROCESSING_DAYS,
    }


async def create_line_change(session: AsyncSession, user: CurrentUser, body: LineChangeIn, lang: str) -> dict:
    sub = await active_subscription(session, user.id)
    if not sub:
        raise err(409, "NO_ACTIVE_SUBSCRIPTION")
    await _assert_none_open(session, user.id, RequestKind.line_change)
    if body.to_line_id == sub.route_id:
        raise err(422, "SAME_LINE")
    if not await route_info(session, body.to_line_id):
        raise err(404, "LINE_NOT_FOUND")
    if not await stop_info(session, body.to_stop_id, body.to_line_id):
        raise err(422, "STOP_NOT_ON_LINE")

    term = sub.term
    today = cairo_today()
    if (
        body.starts_on < today
        or (term and body.starts_on > term.ends_on)
        or (
            body.duration == LineChangeDuration.temporary
            and (not body.ends_on or body.ends_on < body.starts_on or (term and body.ends_on > term.ends_on))
        )
    ):
        raise err(422, "INVALID_DATES")

    guardian_user = await guardian_user_for(session, user.id)
    first_status = RequestStatus.awaiting_guardian if guardian_user else RequestStatus.submitted
    r = Request(
        reference=await _next_reference(session),
        kind=RequestKind.line_change,
        student_id=user.id,
        subscription_id=sub.id,
        language=lang,
        description=body.reason,
        target_route_id=body.to_line_id,
        target_stop_id=body.to_stop_id,
        duration=body.duration,
        starts_on=body.starts_on,
        ends_on=body.ends_on if body.duration == LineChangeDuration.temporary else None,
        student_phone=body.student_phone,
        guardian_name=body.guardian_name,
        guardian_phone=body.guardian_phone,
        guardian_consent=True,
        guardian_user_id=guardian_user,
        status=first_status,
    )
    _add_event(r, first_status, RequestActor.student, user.id)
    return await _commit_new_request(session, r, lang)


async def create_refund(session: AsyncSession, user: CurrentUser, body: RefundIn, lang: str) -> dict:
    if not body.guardian_consent:
        raise err(422, "VALIDATION_ERROR", "guardian_consent must be true")
    sub = await active_subscription(session, user.id)
    paid = await paid_piasters(session, sub) if sub else 0
    if not sub or sub.id != body.subscription_id or paid <= 0:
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
        description=body.explanation,
        refund_reason=body.reason,
        deduction_percent=ded,
        estimated_refund_piasters=estimated,
        guardian_name=body.guardian_name,
        guardian_phone=body.guardian_phone,
        guardian_consent=body.guardian_consent,
        status=RequestStatus.submitted,
    )
    await _save_attachments(r, body.documents, ALLOWED_RECEIPT_TYPES)
    _add_event(r, RequestStatus.submitted, RequestActor.student, user.id)
    return await _commit_new_request(session, r, lang)


async def create_complaint(session: AsyncSession, user: CurrentUser, body: ComplaintIn, lang: str) -> dict:
    await expire_stale_holds(session)
    if body.category == ComplaintCategory.payment:
        sub = await session.scalar(
            select(Subscription).where(Subscription.user_id == user.id).order_by(Subscription.created_at.desc()).limit(1)
        )
        if not sub:
            raise err(409, "NO_SUBSCRIPTION")
    else:
        sub = await active_subscription(session, user.id)
        if not sub:
            raise err(409, "NO_ACTIVE_SUBSCRIPTION")

    if body.happened_on > cairo_today():
        raise err(422, "INVALID_DATES")
    if body.line_id and not await route_info(session, body.line_id):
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
        route_id=body.line_id,
        happened_on=body.happened_on,
        status=RequestStatus.submitted,
    )
    await _save_attachments(r, body.attachments, ALLOWED_PHOTO_TYPES | ALLOWED_RECEIPT_TYPES)
    _add_event(r, RequestStatus.submitted, RequestActor.student, user.id)
    return await _commit_new_request(session, r, lang)


async def create_model_permit(session: AsyncSession, user: CurrentUser, body: ModelPermitIn, lang: str) -> dict:
    if not body.declaration_accepted:
        raise err(422, "VALIDATION_ERROR", "declaration_accepted must be true")
    sub = await active_subscription(session, user.id)
    if not sub:
        raise err(409, "NO_ACTIVE_SUBSCRIPTION")
    if body.entry_date < cairo_today() or body.exit_date < body.entry_date:
        raise err(422, "INVALID_DATES")
    await _assert_none_open(session, user.id, RequestKind.model_permit)

    r = Request(
        reference=await _next_reference(session),
        kind=RequestKind.model_permit,
        student_id=user.id,
        subscription_id=sub.id,
        language=lang,
        description=f"{body.material} ({body.dimensions})",
        model_material=body.material,
        model_dimensions=body.dimensions,
        model_purpose=body.purpose,
        model_purpose_other=body.purpose_other,
        model_destination=body.destination,
        starts_on=body.entry_date,
        entry_time=body.entry_time,
        ends_on=body.exit_date,
        exit_time=body.exit_time,
        supervisor_name=body.supervisor_name,
        status=RequestStatus.submitted,
    )
    _add_event(r, RequestStatus.submitted, RequestActor.student, user.id)
    return await _commit_new_request(session, r, lang)


async def my_requests(session: AsyncSession, student_id: uuid.UUID, kind: Optional[str], lang: str) -> list[dict]:
    q = (
        select(Request)
        .options(selectinload(Request.events), selectinload(Request.attachments))
        .where(Request.student_id == student_id)
    )
    if kind:
        try:
            q = q.where(Request.kind == RequestKind(kind))
        except ValueError:
            raise err(422, "VALIDATION_ERROR", "Unknown kind")
    rows = (await session.scalars(q.order_by(Request.created_at.desc()))).all()
    return [await request_out(session, r, lang) for r in rows]


async def get_my_request(session: AsyncSession, student_id: uuid.UUID, request_id: uuid.UUID, lang: str) -> dict:
    r = await _reload_request(session, request_id)
    if not r or r.student_id != student_id:
        raise err(404, "NOT_FOUND")
    return await request_out(session, r, lang)


async def withdraw_request(session: AsyncSession, student_id: uuid.UUID, request_id: uuid.UUID, lang: str) -> dict:
    q = (
        select(Request)
        .options(selectinload(Request.events), selectinload(Request.attachments))
        .where(Request.id == request_id)
        .with_for_update()
    )
    r = await session.scalar(q)
    if not r or r.student_id != student_id:
        raise err(404, "NOT_FOUND")
    if r.status not in (RequestStatus.awaiting_guardian, RequestStatus.submitted):
        raise err(409, "NOT_WITHDRAWABLE")
    _add_event(r, RequestStatus.withdrawn, RequestActor.student, student_id)
    await session.commit()
    return await request_out(session, r, lang)


# ---- Parent Children & Approvals ----------------------------------------------------------------
def _change_window_end(r: Request) -> Optional[datetime]:
    if not r.guardian_decided_at or r.handled_by is not None:
        return None
    ok_status = (r.status == RequestStatus.submitted and r.guardian_decision == GuardianDecision.approved) or (
        r.status == RequestStatus.rejected and r.guardian_decision == GuardianDecision.refused
    )
    if not ok_status:
        return None
    end = r.guardian_decided_at + GUARDIAN_CHANGE_WINDOW
    return end if utcnow() < end else None


async def parent_children(session: AsyncSession, guardian_id: uuid.UUID, lang: str = "ar") -> dict:
    res = await session.execute(
        text("SELECT student_id FROM guardians WHERE guardian_user_id = :g"), {"g": guardian_id}
    )
    children = []
    for cid in [row.student_id for row in res.all()]:
        stu = await user_profile(session, cid)
        sub = await session.scalar(
            select(Subscription).where(Subscription.user_id == cid).order_by(Subscription.created_at.desc()).limit(1)
        )
        summary = None
        if sub:
            route = await route_info(session, sub.route_id)
            stop = await stop_info(session, sub.stop_id, sub.route_id)
            summary = {
                "status": sub.status.value,
                "line": _line_obj(route, lang) or {"line_id": str(sub.route_id), "code": "", "name": ""},
                "stop": _stop_obj(stop, include_id=False) or {"name": "", "pickup_time": None},
            }
        children.append(
            {
                "student_id": str(cid),
                "name": stu["name"],
                "identifier": stu["identifier"],
                "faculty": stu["faculty"],
                "level": stu["level"],
                "subscription": summary,
            }
        )
    return {"children": children}


async def parent_approvals(session: AsyncSession, guardian_id: uuid.UUID, lang: str = "ar") -> dict:
    q = (
        select(Request)
        .options(selectinload(Request.events), selectinload(Request.attachments))
        .where(Request.guardian_user_id == guardian_id, Request.kind == RequestKind.line_change)
        .order_by(Request.created_at.desc())
    )
    items = []
    for r in (await session.scalars(q)).all():
        stu = await user_profile(session, r.student_id)
        items.append(
            {
                "student_id": str(r.student_id),
                "student_name": stu["name"],
                "request": await request_out(session, r, lang),
                "can_change_until": _change_window_end(r),
            }
        )
    return {"approvals": items}


async def decide_guardian_approval(
    session: AsyncSession, guardian: CurrentUser, request_id: uuid.UUID, decision: GuardianDecision, note: Optional[str], lang: str
) -> dict:
    q = (
        select(Request)
        .options(selectinload(Request.events), selectinload(Request.attachments))
        .where(Request.id == request_id)
        .with_for_update()
    )
    r = await session.scalar(q)
    if not r:
        raise err(404, "NOT_FOUND")
    if r.guardian_user_id != guardian.id:
        raise err(403, "NOT_YOUR_CHILD")
    if r.status != RequestStatus.awaiting_guardian and _change_window_end(r) is None:
        raise err(409, "NOT_AWAITING_GUARDIAN")

    r.guardian_decision = decision
    r.guardian_decided_at = utcnow()
    new_status = RequestStatus.submitted if decision == GuardianDecision.approved else RequestStatus.rejected
    _add_event(r, new_status, RequestActor.guardian, guardian.id, note)
    await session.commit()
    await emit_event(session, "notification.new", {"user_id": str(r.student_id), "kind": "request_update"})
    return await request_out(session, r, lang)


# ---- Office Requests Queue ----------------------------------------------------------------------
CLOSED_STATUSES = (RequestStatus.approved, RequestStatus.rejected, RequestStatus.resolved, RequestStatus.withdrawn)
STAGES = {
    "new": (RequestStatus.submitted,),
    "in_review": (RequestStatus.in_review,),
    "closed": CLOSED_STATUSES,
}
REQUEST_TITLES = {
    "line_change": ("طلب تغيير خط", "Line change"),
    "refund": ("طلب استرداد", "Refund"),
    "complaint": ("شكوى", "Complaint"),
    "model_permit": ("تصريح مجسم", "Model permit"),
}
SUGGESTED_REPLIES = {
    "ar": {"open": "جاري مراجعة طلبك.", "approve": "تمت الموافقة على طلبك.",
           "reject": "نأسف، تعذر قبول طلبك.", "resolve": "تم التعامل مع شكواك."},
    "en": {"open": "Your request is being reviewed.", "approve": "Your request has been approved.",
           "reject": "Sorry, your request could not be approved.", "resolve": "Your complaint has been handled."},
}


def _stage_of(status: RequestStatus) -> str:
    return next((k for k, v in STAGES.items() if status in v), "new")


def _office_scope(role: str) -> list:
    """Which requests each office may see."""
    conds = [Request.status != RequestStatus.awaiting_guardian]
    payment_complaint = and_(Request.kind == RequestKind.complaint, Request.category == ComplaintCategory.payment)
    if role == "finance":
        conds.append(or_(Request.kind == RequestKind.refund, payment_complaint))
    elif role == "transport_admin":
        conds.append(
            or_(
                Request.kind.in_([RequestKind.line_change, RequestKind.model_permit]),
                and_(Request.kind == RequestKind.complaint, Request.category != ComplaintCategory.payment),
            )
        )
    return conds


def _allowed_actions(r: Request) -> list[str]:
    if r.status not in (RequestStatus.submitted, RequestStatus.in_review):
        return []
    actions = ["open"] if r.status == RequestStatus.submitted else []
    return actions + (["resolve"] if r.kind == RequestKind.complaint else ["approve", "reject"])


async def _name_of(session: AsyncSession, user_id: Optional[uuid.UUID]) -> Optional[str]:
    return (await user_profile(session, user_id))["name"] if user_id else None


async def admin_list_requests(
    session: AsyncSession, actor: CurrentUser, kinds: Optional[list[RequestKind]], stage: Optional[str],
    q: Optional[str], page: int, page_size: int, lang: str
) -> dict:
    conds = _office_scope(actor.role)
    if kinds:
        conds.append(Request.kind.in_(kinds))
    if q:
        search = [Request.reference.ilike(f"%{q}%")]
        ids = await _student_ids_matching(session, q)
        if ids:
            search.append(Request.student_id.in_(ids))
        conds.append(or_(*search))

    grouped = dict(
        (await session.execute(select(Request.status, func.count()).where(*conds).group_by(Request.status))).all()
    )
    counts = {k: sum(grouped.get(st, 0) for st in v) for k, v in STAGES.items()}

    if stage:
        conds.append(Request.status.in_(STAGES[stage]))
    total = await session.scalar(select(func.count()).select_from(Request).where(*conds))
    rows = (
        await session.scalars(
            select(Request).where(*conds).order_by(Request.created_at.desc())
            .limit(page_size).offset((page - 1) * page_size)
        )
    ).all()

    items = []
    for r in rows:
        stu = await user_profile(session, r.student_id)
        items.append(
            {
                "request_id": str(r.id),
                "reference": r.reference,
                "kind": r.kind.value,
                "status": r.status.value,
                "stage": _stage_of(r.status),
                "title": REQUEST_TITLES[r.kind.value][1 if lang == "en" else 0],
                "student": {"name": stu["name"], "identifier": stu["identifier"]},
                "received_at": r.created_at,
                "updated_at": r.updated_at,
                "handled_by_name": await _name_of(session, r.handled_by),
            }
        )
    return {"items": items, "total": total, "counts": counts}


async def _office_request(session: AsyncSession, actor: CurrentUser, request_id: uuid.UUID, lock: bool = False) -> Request:
    q = (
        select(Request)
        .options(selectinload(Request.events), selectinload(Request.attachments))
        .where(Request.id == request_id, *_office_scope(actor.role))
    )
    r = await session.scalar(q.with_for_update() if lock else q)
    if not r:
        raise err(404, "NOT_FOUND")
    return r


async def _office_detail(session: AsyncSession, r: Request, lang: str) -> dict:
    stu = await user_profile(session, r.student_id)
    sub = await session.scalar(
        select(Subscription).where(Subscription.user_id == r.student_id)
        .order_by(Subscription.created_at.desc()).limit(1)
    )
    route = await route_info(session, sub.route_id) if sub else None
    actions = _allowed_actions(r)
    language = "en" if r.language == "en" else "ar"
    seats = None
    if r.kind == RequestKind.line_change and r.target_route_id:
        target = await route_info(session, r.target_route_id)
        if target:
            seats = max(target.capacity - await seats_taken(session, r.target_route_id), 0)
    return {
        "request": await request_out(session, r, lang),
        "stage": _stage_of(r.status),
        "student": {
            "student_id": str(r.student_id),
            "name": stu["name"],
            "identifier": stu["identifier"],
            "phone": stu["phone"] or "",
            "faculty": stu["faculty"],
            "level": stu["level"],
            "line": _line_obj(route, lang),
            "subscription_status": sub.status.value if sub else None,
        },
        "allowed_actions": actions,
        "suggested_replies": {k: (v if k in actions else None) for k, v in SUGGESTED_REPLIES[language].items()},
        "reply_language": language,
        "target_seats_available": seats,
        "handled_by_name": await _name_of(session, r.handled_by),
    }


async def admin_get_request(session: AsyncSession, actor: CurrentUser, request_id: uuid.UUID, lang: str) -> dict:
    return await _office_detail(session, await _office_request(session, actor, request_id), lang)


async def admin_act_request(
    session: AsyncSession, actor: CurrentUser, request_id: uuid.UUID, body: RequestActionIn, lang: str
) -> dict:
    r = await _office_request(session, actor, request_id, lock=True)
    if r.status in CLOSED_STATUSES:
        raise err(409, "REQUEST_CLOSED")
    if body.action not in _allowed_actions(r):
        raise err(422, "ACTION_NOT_ALLOWED")
    note = (body.note or "").strip()
    if body.action in ("reject", "resolve") and len(note) < 3:
        raise err(422, "NOTE_REQUIRED")

    by = (
        RequestActor.finance
        if actor.role == "finance"
        else (RequestActor.safety if actor.role == "student_affairs" else RequestActor.transport_office)
    )
    now = utcnow()
    r.handled_by = actor.id

    if body.action == "approve":
        if r.kind == RequestKind.refund:
            sub = await session.get(Subscription, r.subscription_id) if r.subscription_id else None
            paid = await paid_piasters(session, sub) if sub else 0
            amount = body.refund_piasters
            if amount is None and r.refund_reason == RefundReason.standard:
                amount = r.estimated_refund_piasters
            if amount is None or amount > paid:
                raise err(422, "REFUND_AMOUNT_INVALID")
            r.approved_refund_piasters = amount
            if sub:
                sub.status = SubscriptionStatus.cancelled
                sub.cancelled_at = now
        elif r.kind == RequestKind.line_change:
            target = await route_info(session, r.target_route_id, lock=True)
            if not target or target.capacity - await seats_taken(session, r.target_route_id) <= 0:
                raise err(409, "SEAT_UNAVAILABLE")

    new_status = {
        "open": RequestStatus.in_review,
        "approve": RequestStatus.approved,
        "reject": RequestStatus.rejected,
        "resolve": RequestStatus.resolved,
    }[body.action]
    if body.action != "open":
        r.handled_at = now
    _add_event(r, new_status, by, actor.id, note or None)
    await record_audit(session, actor.id, f"request_{body.action}", "requests", r.reference, note)
    await session.commit()
    if body.action == "approve":
        await apply_due_permanent_line_changes(session, r.student_id)
    await emit_event(session, "notification.new", {"user_id": str(r.student_id), "kind": "request_update"})
    return await _office_detail(session, r, lang)


# =============================================================================
# 5F. VIOLATIONS SERVICE (Updated Response Shape per OpenAPI)
# =============================================================================
async def violation_out(session: AsyncSession, v: Violation) -> dict:
    """Crew-facing shape."""
    stu = await user_profile(session, v.student_id) if v.student_id else None
    return {
        "violation_id": str(v.id),
        # Old rows with a rule outside the frontend list are shown as "other"
        "rule": v.rule if v.rule in VIOLATION_RULES else "other",
        "student": (
            {"student_id": str(v.student_id), "name": stu["name"], "identifier": stu["identifier"]} if stu else None
        ),
        "trip_id": str(v.trip_id) if v.trip_id else None,
        "description": v.description,
        "photo_name": v.photo_name or "",
        "status": v.status.value,
        "created_at": v.created_at,
    }


async def admin_violation_out(session: AsyncSession, actor: CurrentUser, v: Violation, lang: str = "ar") -> dict:
    rep = await user_profile(session, v.reported_by_id)
    route = await route_info(session, v.route_id) if v.route_id else None
    decision = None
    if v.status == ViolationStatus.closed and v.outcome:
        decision = {
            "outcome": v.outcome.value,
            "note": v.decision_note or "",
            "by_name": await _name_of(session, v.closed_by_id) or "",
            "at": v.closed_at,
        }
    actions = {ViolationStatus.submitted: ["open", "close"], ViolationStatus.under_review: ["close"]}.get(v.status, [])
    if actor.role not in ("super_admin", "student_affairs"):
        actions = []
    return {
        **await violation_out(session, v),
        "reported_by": {"name": rep["name"], "role": rep["role"] if rep["role"] in CREW_ROLES else "supervisor"},
        "line": _line_obj(route, lang),
        "photo_url": file_url(v.photo_storage_key),
        "opened_by_name": await _name_of(session, v.opened_by_id),
        "decision": decision,
        "allowed_actions": actions,
    }


async def report_violation(session: AsyncSession, reporter: CurrentUser, body: ViolationIn) -> dict:
    student_id = None
    if body.student_identifier:
        student_id = await user_by_identifier(session, body.student_identifier)
        if not student_id:
            raise err(404, "STUDENT_NOT_FOUND")
    route_id = None
    if body.trip_id:
        res = await session.execute(text("SELECT route_id FROM trips WHERE id = :t"), {"t": body.trip_id})
        row = res.first()
        route_id = row.route_id if row else None

    try:
        data = decode_file(body.photo, ALLOWED_PHOTO_TYPES)
    except HTTPException as e:
        if e.status_code == 413:
            raise err(413, "FILE_TOO_LARGE")
        raise err(422, "FILE_TYPE")

    v = Violation(
        trip_id=body.trip_id,
        route_id=route_id,
        student_id=student_id,
        reported_by_id=reporter.id,
        rule=body.rule,
        description=body.description,
        photo_name=body.photo.file_name,
        photo_storage_key=await store_file(data, body.photo.content_type),
    )
    session.add(v)
    await session.commit()
    await session.refresh(v)
    return await violation_out(session, v)


async def my_violations(session: AsyncSession, reporter_id: uuid.UUID) -> dict:
    rows = (
        await session.scalars(
            select(Violation).where(Violation.reported_by_id == reporter_id).order_by(Violation.created_at.desc())
        )
    ).all()
    return {"items": [await violation_out(session, v) for v in rows]}


async def admin_list_violations(
    session: AsyncSession, actor: CurrentUser, status: Optional[str], rule: Optional[str], q: Optional[str],
    page: int, page_size: int, lang: str = "ar"
) -> dict:
    conds = []
    if rule:
        conds.append(Violation.rule == rule)
    if q:
        ids = await _student_ids_matching(session, q)
        conds.append(Violation.student_id.in_(ids))
    grouped = dict(
        (await session.execute(select(Violation.status, func.count()).where(*conds).group_by(Violation.status))).all()
    )
    if status:
        conds.append(Violation.status == ViolationStatus(status))
    total = await session.scalar(select(func.count()).select_from(Violation).where(*conds))
    rows = (
        await session.scalars(
            select(Violation).where(*conds).order_by(Violation.created_at.desc())
            .limit(page_size).offset((page - 1) * page_size)
        )
    ).all()
    return {
        "items": [await admin_violation_out(session, actor, v, lang) for v in rows],
        "total": total,
        "counts": {st.value: grouped.get(st, 0) for st in ViolationStatus},
    }


async def admin_get_violation(session: AsyncSession, actor: CurrentUser, violation_id: uuid.UUID, lang: str) -> dict:
    v = await session.get(Violation, violation_id)
    if not v:
        raise err(404, "NOT_FOUND")
    return await admin_violation_out(session, actor, v, lang)


async def admin_act_violation(
    session: AsyncSession, actor: CurrentUser, violation_id: uuid.UUID, body: ViolationActionIn, lang: str = "ar"
) -> dict:
    v = await session.scalar(select(Violation).where(Violation.id == violation_id).with_for_update())
    if not v:
        raise err(404, "NOT_FOUND")
    if v.status == ViolationStatus.closed:
        raise err(409, "VIOLATION_CLOSED")
    if body.action == "open":
        if v.status != ViolationStatus.submitted:
            raise err(409, "INVALID_TRANSITION")
        v.status = ViolationStatus.under_review
        v.opened_by_id = actor.id
    else:
        if not body.outcome or not (body.note or "").strip():
            raise err(422, "DECISION_REQUIRED")
        v.status = ViolationStatus.closed
        v.outcome = body.outcome
        v.decision_note = body.note.strip()
        v.closed_by_id = actor.id
        v.closed_at = utcnow()
    await record_audit(session, actor.id, f"violation_{body.action}", "violations", str(v.id), body.note or "")
    await session.commit()
    await session.refresh(v)
    return await admin_violation_out(session, actor, v, lang)


async def assert_file_access(session: AsyncSession, user: CurrentUser, key: str) -> None:
    """Owners and the responsible offices only."""
    p = await session.scalar(select(Payment).where(Payment.file_storage_key == key))
    if p and (user.role in ("super_admin", "finance") or p.user_id == user.id):
        return
    r = await session.scalar(
        select(Request).join(RequestAttachment, RequestAttachment.request_id == Request.id)
        .where(RequestAttachment.storage_key == key)
    )
    if r and (user.role in ("super_admin", "finance", "transport_admin") or user.id in (r.student_id, r.guardian_user_id)):
        return
    v = await session.scalar(select(Violation).where(Violation.photo_storage_key == key))
    if v and (user.role in ("super_admin", "student_affairs", "transport_admin") or v.reported_by_id == user.id):
        return
    raise err(404, "FILE_NOT_FOUND")


# =============================================================================
# 6. FASTAPI ROUTERS
# =============================================================================
router = APIRouter(prefix="/api/v1")

ALL_STAFF = ("super_admin", "transport_admin", "finance", "student_affairs", "secretary_general")


# --- Booking Window ---
@router.get("/booking-window", tags=["subscriptions"])
async def route_get_booking_window(
    user: CurrentUser = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
):
    is_admin = user.role in ("super_admin", "transport_admin", "secretary_general")
    return await get_booking_window(session, is_admin=is_admin)


@router.patch("/admin/booking-window", tags=["subscriptions"])
async def route_patch_booking_window(
    body: BookingWindowUpdateIn,
    user: CurrentUser = Depends(require_roles("super_admin", "transport_admin")),
    session: AsyncSession = Depends(get_db_session),
):
    return await update_booking_window(session, user, body)


# --- Subscriptions ---
@router.get("/subscriptions/me", tags=["subscriptions"])
async def route_my_subscription(
    user: CurrentUser = Depends(require_roles("student")),
    lang: str = Depends(get_lang),
    session: AsyncSession = Depends(get_db_session),
):
    return await my_subscription(session, user.id, lang)


@router.post("/subscriptions", tags=["subscriptions"])
async def route_create_subscription(
    body: SubscribeIn,
    user: CurrentUser = Depends(require_roles("student")),
    lang: str = Depends(get_lang),
    idem: Optional[str] = Depends(idempotency_key),
    session: AsyncSession = Depends(get_db_session),
):
    return await run_idempotent(
        session, user.id, idem, "POST:/subscriptions", lambda: create_subscription(session, user.id, body, lang)
    )


@router.post("/subscriptions/{subscription_id}/cancel", tags=["subscriptions"])
async def route_cancel_subscription(
    subscription_id: uuid.UUID,
    user: CurrentUser = Depends(require_roles("student")),
    lang: str = Depends(get_lang),
    idem: Optional[str] = Depends(idempotency_key),
    session: AsyncSession = Depends(get_db_session),
):
    return await run_idempotent(
        session,
        user.id,
        idem,
        f"POST:/subscriptions/{subscription_id}/cancel",
        lambda: cancel_subscription(session, user.id, subscription_id, lang),
    )


# --- Payments ---
@router.get("/payments/instructions", tags=["payments"])
async def route_payment_instructions(
    user: CurrentUser = Depends(require_roles("student")),
    lang: str = Depends(get_lang),
    session: AsyncSession = Depends(get_db_session),
):
    return await payment_instructions(session, user.id, lang)


@router.get("/payments/me", tags=["payments"])
async def route_my_payments(
    user: CurrentUser = Depends(require_roles("student")),
    session: AsyncSession = Depends(get_db_session),
):
    return await my_payments(session, user.id)


@router.post("/payments/receipt", tags=["payments"])
async def route_submit_receipt(
    body: ReceiptIn,
    user: CurrentUser = Depends(require_roles("student")),
    idem: Optional[str] = Depends(idempotency_key),
    session: AsyncSession = Depends(get_db_session),
):
    return await run_idempotent(
        session, user.id, idem, "POST:/payments/receipt", lambda: submit_receipt(session, user.id, body)
    )


@router.get("/admin/payments", tags=["payments"])
async def route_admin_list_payments(
    status: Optional[str] = Query(default=None),
    q: Optional[str] = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    user: CurrentUser = Depends(require_roles("super_admin", "finance", "transport_admin", "secretary_general")),
    lang: str = Depends(get_lang),
    session: AsyncSession = Depends(get_db_session),
):
    return await admin_list_payments(session, status, q, page, page_size, lang)


@router.get("/admin/payments/{payment_id}", tags=["payments"])
async def route_admin_get_payment(
    payment_id: uuid.UUID,
    user: CurrentUser = Depends(require_roles("super_admin", "finance", "transport_admin", "secretary_general")),
    lang: str = Depends(get_lang),
    session: AsyncSession = Depends(get_db_session),
):
    return await admin_get_payment(session, payment_id, lang)


@router.patch("/admin/payments/{payment_id}", tags=["payments"])
async def route_admin_decide_payment(
    payment_id: uuid.UUID,
    body: PaymentDecisionIn,
    user: CurrentUser = Depends(require_roles("super_admin", "finance")),
    lang: str = Depends(get_lang),
    idem: Optional[str] = Depends(idempotency_key),
    session: AsyncSession = Depends(get_db_session),
):
    return await run_idempotent(
        session,
        user.id,
        idem,
        f"PATCH:/admin/payments/{payment_id}",
        lambda: admin_decide_payment(session, user, payment_id, body, lang),
    )


@router.get("/admin/bookings/awaiting-payment", tags=["payments"])
async def route_admin_awaiting_booking(
    identifier: str = Query(..., min_length=1),
    user: CurrentUser = Depends(require_roles("super_admin", "finance")),
    lang: str = Depends(get_lang),
    session: AsyncSession = Depends(get_db_session),
):
    return await admin_awaiting_booking(session, identifier, lang)


@router.post("/admin/payments/office", tags=["payments"])
async def route_admin_office_payment(
    body: OfficePaymentIn,
    user: CurrentUser = Depends(require_roles("super_admin", "finance")),
    lang: str = Depends(get_lang),
    idem: Optional[str] = Depends(idempotency_key),
    session: AsyncSession = Depends(get_db_session),
):
    return await run_idempotent(
        session, user.id, idem, "POST:/admin/payments/office", lambda: admin_office_payment(session, user, body, lang)
    )


# --- Digital Card ---
@router.get("/card/me", tags=["card"])
async def route_my_card(
    user: CurrentUser = Depends(require_roles("student")),
    lang: str = Depends(get_lang),
    session: AsyncSession = Depends(get_db_session),
):
    return await my_card(session, user.id, lang)


# --- Discipline (4 Endpoints) ---
@router.get("/discipline/me", tags=["discipline"])
async def route_my_discipline(
    user: CurrentUser = Depends(require_roles("student")),
    session: AsyncSession = Depends(get_db_session),
):
    return await student_disciplines(session, user.id)


@router.get("/admin/students/{student_id}/discipline", tags=["discipline"])
async def route_admin_get_student_discipline(
    student_id: uuid.UUID,
    user: CurrentUser = Depends(require_roles(*ALL_STAFF)),
    session: AsyncSession = Depends(get_db_session),
):
    return await student_disciplines(session, student_id)


@router.post("/admin/students/{student_id}/discipline", tags=["discipline"])
async def route_admin_issue_discipline(
    student_id: uuid.UUID,
    body: DisciplineCreateIn,
    user: CurrentUser = Depends(require_roles("super_admin", "student_affairs", "transport_admin")),
    idem: Optional[str] = Depends(idempotency_key),
    session: AsyncSession = Depends(get_db_session),
):
    return await run_idempotent(
        session,
        user.id,
        idem,
        f"POST:/admin/students/{student_id}/discipline",
        lambda: issue_discipline(session, user, student_id, body),
    )


@router.post("/admin/discipline/{discipline_id}/lift", tags=["discipline"])
async def route_admin_lift_discipline(
    discipline_id: uuid.UUID,
    body: DisciplineLiftIn,
    user: CurrentUser = Depends(require_roles("super_admin", "student_affairs", "transport_admin")),
    idem: Optional[str] = Depends(idempotency_key),
    session: AsyncSession = Depends(get_db_session),
):
    return await run_idempotent(
        session,
        user.id,
        idem,
        f"POST:/admin/discipline/{discipline_id}/lift",
        lambda: lift_discipline(session, user, discipline_id, body),
    )


# --- Student Requests ---
@router.get("/requests/me", tags=["requests"])
async def route_my_requests(
    kind: Optional[str] = Query(default=None),
    user: CurrentUser = Depends(require_roles("student")),
    lang: str = Depends(get_lang),
    session: AsyncSession = Depends(get_db_session),
):
    return await my_requests(session, user.id, kind, lang)


@router.get("/requests/refund-policy", tags=["requests"])
async def route_refund_policy(
    user: CurrentUser = Depends(require_roles("student")),
    session: AsyncSession = Depends(get_db_session),
):
    return await refund_policy(session, user.id)


@router.get("/requests/{request_id}", tags=["requests"])
async def route_get_my_request(
    request_id: uuid.UUID,
    user: CurrentUser = Depends(require_roles("student")),
    lang: str = Depends(get_lang),
    session: AsyncSession = Depends(get_db_session),
):
    return await get_my_request(session, user.id, request_id, lang)


@router.post("/requests/line-change", tags=["requests"])
async def route_create_line_change(
    body: LineChangeIn,
    user: CurrentUser = Depends(require_roles("student")),
    lang: str = Depends(get_lang),
    idem: Optional[str] = Depends(idempotency_key),
    session: AsyncSession = Depends(get_db_session),
):
    return await run_idempotent(
        session, user.id, idem, "POST:/requests/line-change", lambda: create_line_change(session, user, body, lang)
    )


@router.post("/requests/refund", tags=["requests"])
async def route_create_refund(
    body: RefundIn,
    user: CurrentUser = Depends(require_roles("student")),
    lang: str = Depends(get_lang),
    idem: Optional[str] = Depends(idempotency_key),
    session: AsyncSession = Depends(get_db_session),
):
    return await run_idempotent(
        session, user.id, idem, "POST:/requests/refund", lambda: create_refund(session, user, body, lang)
    )


@router.post("/requests/complaint", tags=["requests"])
async def route_create_complaint(
    body: ComplaintIn,
    user: CurrentUser = Depends(require_roles("student")),
    lang: str = Depends(get_lang),
    idem: Optional[str] = Depends(idempotency_key),
    session: AsyncSession = Depends(get_db_session),
):
    return await run_idempotent(
        session, user.id, idem, "POST:/requests/complaint", lambda: create_complaint(session, user, body, lang)
    )


@router.post("/requests/model-permit", tags=["requests"])
async def route_create_model_permit(
    body: ModelPermitIn,
    user: CurrentUser = Depends(require_roles("student")),
    lang: str = Depends(get_lang),
    idem: Optional[str] = Depends(idempotency_key),
    session: AsyncSession = Depends(get_db_session),
):
    return await run_idempotent(
        session, user.id, idem, "POST:/requests/model-permit", lambda: create_model_permit(session, user, body, lang)
    )


@router.post("/requests/{request_id}/withdraw", tags=["requests"])
async def route_withdraw_request(
    request_id: uuid.UUID,
    user: CurrentUser = Depends(require_roles("student")),
    lang: str = Depends(get_lang),
    idem: Optional[str] = Depends(idempotency_key),
    session: AsyncSession = Depends(get_db_session),
):
    return await run_idempotent(
        session,
        user.id,
        idem,
        f"POST:/requests/{request_id}/withdraw",
        lambda: withdraw_request(session, user.id, request_id, lang),
    )


# --- Parent Endpoints ---
@router.get("/parent/children", tags=["parent"])
async def route_parent_children(
    user: CurrentUser = Depends(require_roles("parent")),
    lang: str = Depends(get_lang),
    session: AsyncSession = Depends(get_db_session),
):
    return await parent_children(session, user.id, lang)


@router.get("/parent/approvals", tags=["parent"])
async def route_parent_approvals(
    user: CurrentUser = Depends(require_roles("parent")),
    lang: str = Depends(get_lang),
    session: AsyncSession = Depends(get_db_session),
):
    return await parent_approvals(session, user.id, lang)


@router.post("/parent/approvals/{request_id}/approve", tags=["parent"])
async def route_parent_approve(
    request_id: uuid.UUID,
    body: GuardianDecisionIn = GuardianDecisionIn(),
    user: CurrentUser = Depends(require_roles("parent")),
    lang: str = Depends(get_lang),
    idem: Optional[str] = Depends(idempotency_key),
    session: AsyncSession = Depends(get_db_session),
):
    return await run_idempotent(
        session,
        user.id,
        idem,
        f"POST:/parent/approvals/{request_id}/approve",
        lambda: decide_guardian_approval(session, user, request_id, GuardianDecision.approved, body.note, lang),
    )


@router.post("/parent/approvals/{request_id}/refuse", tags=["parent"])
async def route_parent_refuse(
    request_id: uuid.UUID,
    body: GuardianDecisionIn = GuardianDecisionIn(),
    user: CurrentUser = Depends(require_roles("parent")),
    lang: str = Depends(get_lang),
    idem: Optional[str] = Depends(idempotency_key),
    session: AsyncSession = Depends(get_db_session),
):
    return await run_idempotent(
        session,
        user.id,
        idem,
        f"POST:/parent/approvals/{request_id}/refuse",
        lambda: decide_guardian_approval(session, user, request_id, GuardianDecision.refused, body.note, lang),
    )


# --- Admin Requests Queue ---
@router.get("/admin/requests", tags=["requests"])
async def route_admin_list_requests(
    kind: Optional[list[RequestKind]] = Query(default=None),
    stage: Optional[str] = Query(default=None, pattern="^(new|in_review|closed)$"),
    q: Optional[str] = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    user: CurrentUser = Depends(require_roles("super_admin", "transport_admin", "finance")),
    lang: str = Depends(get_lang),
    session: AsyncSession = Depends(get_db_session),
):
    return await admin_list_requests(session, user, kind, stage, q, page, page_size, lang)


@router.get("/admin/requests/{request_id}", tags=["requests"])
async def route_admin_get_request(
    request_id: uuid.UUID,
    user: CurrentUser = Depends(require_roles("super_admin", "transport_admin", "finance")),
    lang: str = Depends(get_lang),
    session: AsyncSession = Depends(get_db_session),
):
    return await admin_get_request(session, user, request_id, lang)


@router.patch("/admin/requests/{request_id}", tags=["requests"])
async def route_admin_act_request(
    request_id: uuid.UUID,
    body: RequestActionIn,
    user: CurrentUser = Depends(require_roles("super_admin", "transport_admin", "finance")),
    lang: str = Depends(get_lang),
    idem: Optional[str] = Depends(idempotency_key),
    session: AsyncSession = Depends(get_db_session),
):
    return await run_idempotent(
        session, user.id, idem, f"PATCH:/admin/requests/{request_id}",
        lambda: admin_act_request(session, user, request_id, body, lang),
    )


# --- Violations ---
@router.post("/violations", tags=["violations"])
async def route_report_violation(
    body: ViolationIn,
    user: CurrentUser = Depends(require_roles(*CREW_ROLES)),
    idem: Optional[str] = Depends(idempotency_key),
    session: AsyncSession = Depends(get_db_session),
):
    return await run_idempotent(session, user.id, idem, "POST:/violations", lambda: report_violation(session, user, body))


@router.get("/violations/mine", tags=["violations"])
async def route_my_violations(
    user: CurrentUser = Depends(require_roles(*CREW_ROLES)),
    session: AsyncSession = Depends(get_db_session),
):
    return await my_violations(session, user.id)


@router.get("/admin/violations", tags=["violations"])
async def route_admin_list_violations(
    status: Optional[ViolationStatus] = None,
    rule: Optional[str] = None,
    q: Optional[str] = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    user: CurrentUser = Depends(require_roles("super_admin", "student_affairs", "transport_admin")),
    lang: str = Depends(get_lang),
    session: AsyncSession = Depends(get_db_session),
):
    return await admin_list_violations(session, user, status, rule, q, page, page_size, lang)


@router.get("/admin/violations/{violation_id}", tags=["violations"])
async def route_admin_get_violation(
    violation_id: uuid.UUID,
    user: CurrentUser = Depends(require_roles("super_admin", "student_affairs", "transport_admin")),
    lang: str = Depends(get_lang),
    session: AsyncSession = Depends(get_db_session),
):
    return await admin_get_violation(session, user, violation_id, lang)


@router.patch("/admin/violations/{violation_id}", tags=["violations"])
async def route_admin_act_violation(
    violation_id: uuid.UUID,
    body: ViolationActionIn,
    user: CurrentUser = Depends(require_roles("super_admin", "student_affairs")),
    lang: str = Depends(get_lang),
    idem: Optional[str] = Depends(idempotency_key),
    session: AsyncSession = Depends(get_db_session),
):
    return await run_idempotent(
        session, user.id, idem, f"PATCH:/admin/violations/{violation_id}",
        lambda: admin_act_violation(session, user, violation_id, body, lang),
    )


# --- File Serving ---
@router.get("/files/{storage_key}", tags=["files"])
async def route_serve_file(
    storage_key: str,
    user: CurrentUser = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
):
    if "/" in storage_key or "\\" in storage_key or ".." in storage_key:
        raise err(400, "INVALID_FILE_KEY")
    await assert_file_access(session, user, storage_key)
    path = os.path.join(UPLOAD_DIR, storage_key)
    if not os.path.isfile(path):
        raise err(404, "FILE_NOT_FOUND")
    return FileResponse(path)
