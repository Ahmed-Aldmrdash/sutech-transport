"""
==============================================================================
Ahmed Shafiq's Complete Backend Module (Async SQLAlchemy 2.0 + FastAPI)
Modules Covered:
  1. Subscriptions & Booking Window (Holds 24h, Capacity Sync with Nabil's lines)
  2. Payments & Receipts (Base64 <= 5MB, Bank Transfer/Deposit, Office Visa)
  3. Digital Card (Ed25519 Signed QR - 30s TTL, verify_card_token)
  4. Student & Parent Requests (Line Change, Refund, Complaint, Model Permit)
  5. Violations (Crew reporting, Student view, Student Affairs/Transport review)
  6. File Serving Endpoint (GET /files/{storage_key})
==============================================================================
"""
import base64
import hashlib
import binascii
import enum
import json
import logging
import mimetypes
import os
import re
import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Callable, Literal, Optional
from zoneinfo import ZoneInfo

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi import APIRouter, Depends, Header, HTTPException, Query
from fastapi.encoders import jsonable_encoder
from fastapi.responses import FileResponse, Response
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
    LargeBinary,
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

from app.common.i18n import faculty_label, person_name, request_lang, term_label
from app.db.base import Base
from app.db.session import get_db_session
from app.modules.operations.service import hhmm
from app.modules.auth.dependencies import get_current_account, require_roles as shared_require_roles, require_same_origin
from app.modules.auth.models import Account

log = logging.getLogger(__name__)

# =============================================================================
# 1. CONSTANTS & HELPERS
# =============================================================================
CAIRO = ZoneInfo("Africa/Cairo")
UTC = timezone.utc

HOLD_DURATION = timedelta(hours=24)
# مطابقة الحالات مع الاتفاق المشترك (reserved, payment_review, active)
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
        "bank_name": "البنك الأهلي المصري (بيانات تجريبية)",
        "account_name": "جامعة السويدي للتكنولوجيا - حساب المواصلات التجريبي",
        "account_number": "0000000000000000",
        "iban": "EG000000000000000000000000000",
        "swift_code": "DEMOEGCAXXX",
        "currency": "EGP",
    },
    "cashier_room": "045A",
    "transport_room": "039A",
    "office_hours": "الأحد - الخميس (09:00 ص - 03:00 م)",
    "receipt_max_bytes": MAX_FILE_BYTES,
    "receipt_content_types": sorted(ALLOWED_RECEIPT_TYPES),
}

REQUEST_TITLES = {
    "change_line": ("طلب تغيير خط السير", "Line change request"),
    "refund": ("طلب استرداد", "Refund request"),
    "complaint": ("شكوى", "Complaint"),
    "model_permit": ("تصريح مجسم هندسي", "Model permit request"),
}


def utcnow() -> datetime:
    return datetime.now(UTC)


def cairo_today() -> date:
    return datetime.now(CAIRO).date()


def err(status: int, code: str, message: str = "") -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "message": message or code})


def pg_enum(py_enum: type[enum.Enum], name: str) -> Enum:
    return Enum(py_enum, name=name, values_callable=lambda e: [m.value for m in e])


COMPLAINT_CATEGORY_AR = {
    "driver_behaviour": "سلوك السائق",
    "delay": "تأخير",
    "bus_condition": "حالة الحافلة",
    "crowding": "زحام",
    "safety": "السلامة",
    "payment": "الدفع",
    "other": "أخرى",
}


def notify(
    session: AsyncSession,
    account_id: Optional[uuid.UUID],
    kind: str,
    title: str,
    body: str,
    target: Optional[str] = None,
    target_id: Optional[str] = None,
) -> None:
    """Queue an in-app notification; it is saved with the caller's commit."""
    if not account_id:
        return
    from app.modules.community.models import Notification

    session.add(Notification(
        account_id=account_id, kind=kind, title=title[:200], body=body[:1000],
        link_target=target, link_id=target_id,
    ))


def _request_link(r: "Request") -> tuple[str, str]:
    return ("complaint" if r.kind == RequestKind.complaint else "request", str(r.id))


REQUEST_DECISION_TITLES_AR = {
    "in_review": "بدأت مراجعة طلبك",
    "approved": "تمت الموافقة على طلبك",
    "rejected": "تم رفض طلبك",
    "resolved": "تم الرد على شكواك",
}


def notify_student_of_decision(session: AsyncSession, r: "Request", status: "RequestStatus", note: Optional[str]) -> None:
    """Tell the student the office moved their request (opened, approved, rejected, answered)."""
    title = REQUEST_DECISION_TITLES_AR.get(status.value)
    if not title:
        return
    body = f"{REQUEST_TITLES[r.kind.value][0]} رقم {r.reference}."
    if note and status.value != "in_review":
        body = f"{body} {note}"
    target, target_id = _request_link(r)
    notify(session, r.student_id, "request_update", title, body, target, target_id)


# A receipt can predate the booking by a little (paid at the bank, booked in the app later).
PAID_BEFORE_BOOKING_GRACE = timedelta(days=7)


async def emit_event(session: AsyncSession, event_type: str, payload: dict) -> None:
    """Hook لإرسال الإشعارات ورسائل WebSocket."""
    log.info("event %s %s", event_type, payload)


async def record_audit(
    session: AsyncSession,
    actor_id: uuid.UUID,
    action: str,
    area: str,
    target: str,
    detail: str = "",
) -> None:
    """تسجيل العمليات في جدول الـ Audit ضمن نفس الـ Transaction."""
    try:
        from app.common.audit import write_audit  # type: ignore
        await write_audit(session, actor_id=actor_id, action=action, area=area, target=target, detail=detail)
    except ImportError:
        log.info("audit actor=%s action=%s area=%s target=%s detail=%s", actor_id, action, area, target, detail)


# =============================================================================
# 2. DATABASE MODELS (Async SQLAlchemy 2.0 + UUID PKs)
# =============================================================================
class SubscriptionStatus(str, enum.Enum):
    reserved = "reserved"  # حجز مبدئي لمدة 24 ساعة
    payment_review = "payment_review"    # تم رفع الإيصال وتحت المراجعة
    active = "active"                    # مفعل
    expired = "expired"                  # انتهت مهلة الـ 24 ساعة أو الترم
    cancelled = "cancelled"              # ملغي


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
    hse = "hse"
    registration = "registration"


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


class ViolationStatus(str, enum.Enum):
    submitted = "submitted"
    under_review = "under_review"
    closed = "closed"


class ViolationOutcome(str, enum.Enum):
    warning = "warning"
    investigation = "investigation"
    dismissed = "dismissed"


class StoredFile(Base):
    """A copy of every upload in the database, so files outlive a host's temporary disk."""

    __tablename__ = "stored_files"

    storage_key: Mapped[str] = mapped_column(String(80), primary_key=True)
    content_type: Mapped[str] = mapped_column(String(100), nullable=False)
    data: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class Term(Base):
    __tablename__ = "terms"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    starts_on: Mapped[date] = mapped_column(Date, nullable=False)
    ends_on: Mapped[date] = mapped_column(Date, nullable=False)
    is_current: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false", index=True)
    # The university sets the term's fee (same for every line) and the day students first see their bus.
    fee_piasters: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    bus_details_from: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class BookingWindow(Base):
    """فترة الحجز للترم (يفتحها ويمدها ويقفلها مكتب النقل)."""
    __tablename__ = "booking_windows"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    term_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("terms.id"), nullable=False, unique=True)
    opens_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    closes_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    history: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

    term: Mapped["Term"] = relationship()


class GuardianStudentLink(Base):
    """Verified parent/student relationship; names and phone text are not identity proof."""
    __tablename__ = "guardian_student_links"
    __table_args__ = (UniqueConstraint("guardian_account_id", "student_account_id"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    guardian_account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("auth_accounts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    student_account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("auth_accounts.id", ondelete="CASCADE"), nullable=False, index=True
    )


class Subscription(Base):
    """
    جدول الاشتراكات المشترك:
    يحتوي على الأعمدة المتفق عليها للربط مع نبيل (id, user_id, line_id, stop_id, status, reserved_until, start_date, end_date)
    بالإضافة لتفاصيل السعر والترم.
    """
    __tablename__ = "subscriptions"
    __table_args__ = (
        Index(
            "uq_subscriptions_one_live_per_user_term",
            "student_id",
            "term_id",
            unique=True,
            postgresql_where=text("status IN ('reserved','payment_review','active')"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column("student_id", UUID(as_uuid=True), nullable=False, index=True)  # auth_accounts.id
    term_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("terms.id"), nullable=False, index=True)
    line_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)    # lines.id (Nabil)
    stop_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)     # stops.id (Nabil)
    status: Mapped[SubscriptionStatus] = mapped_column(
        pg_enum(SubscriptionStatus, "subscription_status"),
        nullable=False,
        default=SubscriptionStatus.reserved,
        index=True,
    )
    price_piasters: Mapped[int] = mapped_column(BigInteger, nullable=False)
    # The office's own choice of bus for this student; null means the system places them by stop.
    bus_assignment_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True)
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
    target_line_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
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
    line_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    happened_on: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    model_dimensions: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)  # لتصريح المجسم
    permit_details: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)

    # Office handling
    handled_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    handled_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    action_taken: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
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
    """المخالفات المسجلة من السائق/المشرف ومراجعتها من شؤون الطلاب وإدارة النقل."""
    __tablename__ = "violations"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    trip_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    line_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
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
    photo_storage_key: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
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
# 3. PYDANTIC SCHEMAS
# =============================================================================
class SubscribeIn(BaseModel):
    line_id: uuid.UUID
    stop_id: uuid.UUID


class BookingWindowUpdateIn(BaseModel):
    action: str = Field(pattern="^(open|extend|close)$")
    opens_at: Optional[datetime] = Field(...)
    closes_at: Optional[datetime] = Field(...)
    note: Optional[str] = Field(..., max_length=500)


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
    line_id: uuid.UUID = Field(alias="to_line_id")
    stop_id: uuid.UUID = Field(alias="to_stop_id")
    duration: LineChangeDuration
    starts_on: date
    ends_on: Optional[date] = Field(...)
    reason: str = Field(min_length=3, max_length=1000)
    student_phone: str
    guardian_name: str
    guardian_phone: str


class RefundIn(BaseModel):
    guardian_name: str
    guardian_phone: str
    guardian_consent: bool = Field(...)
    subscription_id: uuid.UUID
    reason: RefundReason
    explanation: str = Field(min_length=3, max_length=2000)
    documents: list[ReceiptFileIn] = Field(...)


class ComplaintIn(BaseModel):
    category: ComplaintCategory
    line_id: Optional[uuid.UUID] = Field(...)
    description: str = Field(min_length=3, max_length=2000)
    happened_on: date
    attachments: list[ReceiptFileIn] = Field(...)


class ModelPermitIn(BaseModel):
    material: str = Field(min_length=2, max_length=100)
    dimensions: str = Field(min_length=2, max_length=100)
    purpose: Literal["display", "transport", "storage", "other"]
    purpose_other: Optional[str] = Field(..., min_length=2, max_length=100)
    destination: str = Field(min_length=2, max_length=100)
    entry_date: date
    entry_time: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    exit_date: date
    exit_time: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    supervisor_name: str = Field(min_length=3, max_length=100)
    declaration_accepted: Literal[True]


class GuardianDecisionIn(BaseModel):
    note: Optional[str] = Field(..., max_length=500)


class PaymentDecisionIn(BaseModel):
    decision: str = Field(pattern="^(approve|reject)$")
    reason: Optional[str] = Field(...)


class OfficePaymentIn(BaseModel):
    subscription_id: uuid.UUID
    reference_number: str = Field(min_length=1, max_length=100)
    amount_piasters: int = Field(gt=0)
    paid_on: date
    payer_name: str


class RequestActionIn(BaseModel):
    action: str = Field(pattern="^(open|approve|reject|resolve|forward)$")
    note: Optional[str] = Field(..., max_length=1000)
    refund_piasters: Optional[int] = Field(..., ge=0)
    forward_to: Optional[str] = Field(default=None, pattern="^(registration|hse|guardian)$")
    action_taken: Optional[bool] = None


class ViolationIn(BaseModel):
    trip_id: Optional[uuid.UUID] = Field(...)
    student_identifier: Optional[str] = Field(...)
    rule: Literal[
        "unapproved_model", "photographing", "bullying", "cleanliness", "smoking", "noise",
        "unsafe_boarding", "refused_id", "bad_language", "not_subscribed", "distracting_driver",
        "damage", "seating", "other",
    ]
    description: str = Field(min_length=10, max_length=500)
    photo: Optional[ReceiptFileIn] = Field(...)


class ViolationActionIn(BaseModel):
    action: str = Field(pattern="^(open|close)$")
    outcome: Optional[ViolationOutcome] = Field(...)
    note: Optional[str] = Field(..., max_length=500)


# =============================================================================
# 4. AUTH & SHARED ASYNC SERVICE HELPERS
# =============================================================================
# Use the same opaque sut_session account as every other backend module.
CurrentUser = Account
get_current_user = get_current_account

def require_roles(*roles: str) -> Callable:
    return shared_require_roles(*roles)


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


# ---- Cross-module async queries (Nabil's lines/stops & Mahmoud's accounts) ----------------
async def route_info(session: AsyncSession, line_id: uuid.UUID, lock: bool = False):
    """قراءة بيانات الخط والسعة والسعر من جدول routes الخاص بنبيل."""
    sql = "SELECT id, code, CASE WHEN :lang = 'en' AND COALESCE(en_name, '') <> '' THEN en_name ELSE ar_name END AS name, total_seats AS capacity, price_piasters AS price, is_active FROM lines WHERE id = :i"
    res = await session.execute(text(sql + (" FOR UPDATE" if lock else "")), {"i": line_id, "lang": request_lang()})
    return res.first()


async def stop_info(session: AsyncSession, stop_id: uuid.UUID, line_id: uuid.UUID):
    """قراءة بيانات المحطة من جدول stops الخاص بنبيل."""
    res = await session.execute(
        text("SELECT id, CASE WHEN :lang = 'en' AND COALESCE(en_name, '') <> '' THEN en_name ELSE ar_name END AS name, pickup_time FROM stops WHERE id = :s AND line_id = :r"),
        {"s": stop_id, "r": line_id, "lang": request_lang()},
    )
    return res.first()


async def seats_taken(session: AsyncSession, line_id: uuid.UUID) -> int:
    """
    قاعدة الربط المشترك:
    حساب المقاعد المحجوزة = الاشتراكات الـ active + الاشتراكات الـ payment_review
    + الاشتراكات الـ reserved اللي لسه ما عدّاش عليها 24 ساعة.
    """
    now = utcnow()
    q = select(func.count()).select_from(Subscription).where(
        Subscription.line_id == line_id,
        or_(
            Subscription.status.in_([SubscriptionStatus.active, SubscriptionStatus.payment_review]),
            (Subscription.status == SubscriptionStatus.reserved) & (Subscription.reserved_until > now),
        ),
    )
    return (await session.scalar(q)) or 0


async def user_basic(session: AsyncSession, user_id: uuid.UUID) -> dict:
    res = await session.execute(text("SELECT name, name_ar, identifier, phone, faculty, faculty_ar, level FROM auth_accounts WHERE id = :i"), {"i": user_id})
    row = res.first()
    return (
        {"name": person_name(row.name, row.name_ar), "identifier": row.identifier, "phone": row.phone, "faculty": (row.faculty_ar if request_lang() == "ar" and row.faculty_ar else faculty_label(row.faculty)), "level": row.level}
        if row
        else {"name": "", "identifier": "", "phone": None, "faculty": None, "level": None}
    )


async def user_by_identifier(session: AsyncSession, identifier: str) -> Optional[uuid.UUID]:
    return await session.scalar(
        text("SELECT id FROM auth_accounts WHERE identifier = :i LIMIT 1"), {"i": identifier.strip()}
    )


async def guardian_user_for(session: AsyncSession, student_id: uuid.UUID) -> Optional[uuid.UUID]:
    return await session.scalar(
        select(GuardianStudentLink.guardian_account_id)
        .where(GuardianStudentLink.student_account_id == student_id)
        .limit(1)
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


def store_file(session: AsyncSession, data: bytes, content_type: str = "application/octet-stream") -> str:
    """Save to the upload folder and, in the same transaction, to the database."""
    ext = mimetypes.guess_extension(content_type) or ""
    key = f"{uuid.uuid4().hex}{ext}"
    session.add(StoredFile(storage_key=key, content_type=content_type, data=data))
    try:
        os.makedirs(UPLOAD_DIR, exist_ok=True)
        with open(os.path.join(UPLOAD_DIR, key), "wb") as fh:
            fh.write(data)
    except OSError:
        log.warning("Could not write upload %s to disk; the database copy is kept", key)
    return key


def file_url(storage_key: Optional[str]) -> Optional[str]:
    return f"/api/v1/files/{storage_key}" if storage_key else None


# =============================================================================
# 5A. SUBSCRIPTIONS & BOOKING WINDOW SERVICE
# =============================================================================
async def expire_stale_holds(session: AsyncSession) -> None:
    """إلغاء الحجوزات المبدئية (reserved) التي تخطت 24 ساعة لتحرير المقعد."""
    res = await session.execute(
        text(
            "UPDATE subscriptions SET status = 'expired', updated_at = now() "
            "WHERE status = 'reserved' AND reserved_until < now()"
        )
    )
    if res.rowcount:
        await session.commit()


async def apply_due_permanent_line_changes(session: AsyncSession, user_id: Optional[uuid.UUID] = None) -> None:
    """تطبيق طلبات تغيير الخط الدائم المعتمدة التي حلّ موعد سريانها تلقائياً."""
    today = cairo_today()
    q = select(Request).where(
        Request.kind == RequestKind.change_line,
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
        if r.subscription_id and r.target_line_id and r.target_stop_id:
            sub = await session.get(Subscription, r.subscription_id)
            if sub and sub.status == SubscriptionStatus.active:
                sub.line_id = r.target_line_id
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
        "term_name": term_label(term.name),
        "status": status,
        "opens_at": win.opens_at if win else None,
        "closes_at": win.closes_at if win else None,
        "history": (
            [{**h, "by_name": person_name(h.get("by_name") or "", h.get("by_name_ar"))} for h in (win.history or [])]
            if (win and is_admin) else []
        ),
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
        # The office may move the closing time later or earlier, as long as it is still ahead.
        if not body.closes_at or body.closes_at <= now or (win.opens_at and body.closes_at <= win.opens_at):
            raise err(422, "EXTEND_MUST_BE_LATER")
        win.closes_at = body.closes_at
        audit_action = "booking_extended"
    else:  # close
        if _compute_window_status(win) != "open":
            raise err(409, "ALREADY_CLOSED")
        win.closes_at = now
        audit_action = "booking_closed"

    entry = {
        "action": body.action,
        "opens_at": win.opens_at.isoformat() if win.opens_at else None,
        "closes_at": win.closes_at.isoformat() if win.closes_at else None,
        "by_name": user.name,
        "by_name_ar": user.name_ar,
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
        "status": p.status.value,
        "rejection_reason": p.rejection_reason,
        "file_name": p.file_name,
        "submitted_at": p.created_at,
        "reviewed_at": p.reviewed_at,
    }


async def subscription_out(session: AsyncSession, s: Subscription) -> dict:
    route = await route_info(session, s.line_id)
    stop = await stop_info(session, s.stop_id, s.line_id)
    latest = s.payments[-1] if s.payments else None
    return {
        "subscription_id": str(s.id),
        "status": s.status.value,
        "term": ({"term_id": str(s.term.id), "name": term_label(s.term.name),
                  "starts_on": s.term.starts_on, "ends_on": s.term.ends_on} if s.term else None),
        "line": ({"line_id": str(s.line_id), "code": route.code if route else "",
                  "name": route.name if route else ""}),
        "stop": ({"stop_id": str(s.stop_id), "name": stop.name if stop else "",
                  "pickup_time": hhmm(stop.pickup_time) if stop else None}),
        "price_piasters": s.price_piasters,
        "reserved_at": s.created_at,
        "hold_expires_at": s.reserved_until,
        "activated_at": s.activated_at,
        "latest_payment": ({"payment_id": str(latest.id), "status": latest.status.value,
                             "rejection_reason": latest.rejection_reason,
                             "submitted_at": latest.created_at} if latest else None),
    }


async def my_subscription(session: AsyncSession, user_id: uuid.UUID) -> dict:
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
    term = await session.scalar(select(Term).where(Term.is_current.is_(True)).limit(1))
    renewal = None
    if s and term and s.term_id != term.id:
        # Last term's booking: the page offers to book the same line and stop again (renewal).
        if s.status in (SubscriptionStatus.active, SubscriptionStatus.expired):
            line = await route_info(session, s.line_id)
            stop = await stop_info(session, s.stop_id, s.line_id) if s.stop_id else None
            if line and line.is_active and stop:
                renewal = {"line_id": str(s.line_id), "line_code": line.code, "line_name": line.name,
                           "stop_id": str(s.stop_id), "stop_name": stop.name,
                           "previous_term": term_label(s.term.name) if s.term else ""}
        s = None
    return {"subscription": await subscription_out(session, s) if s else None, "renewal": renewal}


async def create_subscription(session: AsyncSession, user_id: uuid.UUID, body: SubscribeIn) -> dict:
    await expire_stale_holds(session)
    term = await current_term(session)
    win = await session.scalar(select(BookingWindow).where(BookingWindow.term_id == term.id))
    # Students and employees book only while the transport office keeps the window open,
    # never during the term.
    if _compute_window_status(win) != "open":
        raise err(409, "BOOKING_CLOSED", "Booking window is currently closed")

    route = await route_info(session, body.line_id, lock=True)
    if not route or not route.is_active:
        raise err(404, "LINE_NOT_FOUND", "Route not found or inactive")
    if not await stop_info(session, body.stop_id, body.line_id):
        raise err(422, "STOP_NOT_ON_LINE", "Stop does not belong to this route")

    existing = await session.scalar(
        select(Subscription.id).where(
            Subscription.user_id == user_id,
            Subscription.term_id == term.id,
            Subscription.status.in_(LIVE_SUB_STATUSES),
        )
    )
    if existing:
        raise err(409, "ALREADY_SUBSCRIBED")

    # قاعدة السعة المشتركة: route.capacity - (active + reserved < 24h)
    taken = await seats_taken(session, body.line_id)
    if route.capacity - taken <= 0:
        raise err(409, "SEAT_UNAVAILABLE", "No seats available on this route")

    account = await session.get(Account, user_id)
    is_free_employee = bool(account and account.role == "employee")
    s = Subscription(
        user_id=user_id,
        term_id=term.id,
        line_id=body.line_id,
        stop_id=body.stop_id,
        # Ahmed, 22 Dec: an employee's subscription is free and active at once (no payment, no office review).
        status=SubscriptionStatus.active if is_free_employee else SubscriptionStatus.reserved,
        price_piasters=0 if is_free_employee else route.price,
        reserved_until=None if is_free_employee else utcnow() + HOLD_DURATION,
        activated_at=utcnow() if is_free_employee else None,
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
    return await subscription_out(session, s_loaded)


async def cancel_subscription(session: AsyncSession, user_id: uuid.UUID, sub_id: uuid.UUID) -> dict:
    await expire_stale_holds(session)
    q = select(Subscription).options(selectinload(Subscription.term), selectinload(Subscription.payments)).where(Subscription.id == sub_id).with_for_update()
    s = await session.scalar(q)
    if not s or s.user_id != user_id:
        raise err(404, "NOT_FOUND")
    account = await session.get(Account, user_id)
    employee_free_pending = (
        s.status == SubscriptionStatus.payment_review
        and s.price_piasters == 0
        and account is not None
        and account.role == "employee"
        and any(p.status == PaymentStatus.pending_review and p.amount_piasters == 0 for p in s.payments)
    )
    if s.status != SubscriptionStatus.reserved and not employee_free_pending:
        raise err(409, "NOT_CANCELLABLE")
    if employee_free_pending:
        for payment in s.payments:
            if payment.status == PaymentStatus.pending_review:
                payment.status = PaymentStatus.rejected
                payment.rejection_reason = "Employee withdrew the free subscription request"
    s.status = SubscriptionStatus.cancelled
    s.cancelled_at = utcnow()
    await session.commit()
    return await subscription_out(session, s)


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
    """يحدد الخط والمحطة الفعليين للطالب في تاريخ معين (يأخذ في الاعتبار تغيير الخط الدائم والمؤقت)."""
    on = on or cairo_today()
    sub = await active_subscription(session, user_id)
    if not sub:
        return None
    temp = await session.scalar(
        select(Request)
        .where(
            Request.student_id == user_id,
            Request.kind == RequestKind.change_line,
            Request.status == RequestStatus.approved,
            Request.duration == LineChangeDuration.temporary,
            Request.starts_on <= on,
            Request.ends_on >= on,
        )
        .order_by(Request.handled_at.desc())
        .limit(1)
    )
    return (temp.target_line_id, temp.target_stop_id) if temp else (sub.line_id, sub.stop_id)


# =============================================================================
# 5B. PAYMENTS & RECEIPTS SERVICE
# =============================================================================
async def payment_instructions(session: AsyncSession, user_id: uuid.UUID) -> dict:
    row = await session.get(PaymentSetting, "instructions")
    stored = row.value if row else {}
    legacy_bank = {key: stored[key] for key in ("bank_name", "account_name", "account_number", "iban", "swift_code", "currency") if key in stored}
    data = {**DEFAULT_PAYMENT_INSTRUCTIONS, **{key: val for key, val in stored.items() if key in DEFAULT_PAYMENT_INSTRUCTIONS}}
    if isinstance(stored.get("bank"), dict):
        data["bank"] = {**DEFAULT_PAYMENT_INSTRUCTIONS["bank"], **stored["bank"]}
    elif legacy_bank:
        data["bank"] = {**DEFAULT_PAYMENT_INSTRUCTIONS["bank"], **legacy_bank}
    data["amount_piasters"] = 1500000
    sub = await session.scalar(
        select(Subscription)
        .where(
            Subscription.user_id == user_id,
            Subscription.status.in_([SubscriptionStatus.reserved, SubscriptionStatus.payment_review]),
        )
        .limit(1)
    )
    data["amount_piasters"] = sub.price_piasters if sub else 1500000
    return data


async def my_payments(session: AsyncSession, user_id: uuid.UUID) -> list[dict]:
    res = await session.scalars(
        select(Payment).where(Payment.user_id == user_id).order_by(Payment.created_at.desc())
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
    if body.paid_on > cairo_today() or body.paid_on < sub.created_at.astimezone(CAIRO).date() - PAID_BEFORE_BOOKING_GRACE:
        raise err(422, "VALIDATION_ERROR", "paid_on must be between the booking day and today")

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
        file_storage_key=store_file(session, data, body.receipt.content_type),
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
        text("SELECT id FROM auth_accounts WHERE identifier ILIKE :q OR name ILIKE :q"), {"q": f"%{q}%"}
    )
    return [r.id for r in res.all()]


async def admin_payment_out(session: AsyncSession, p: Payment, detail: bool = False) -> dict:
    stu = await user_basic(session, p.user_id)
    reviewer = (await user_basic(session, p.reviewed_by))["name"] if p.reviewed_by else None
    sub = await session.get(Subscription, p.subscription_id)
    out = {
        **payment_out(p),
        "student": {"student_id": str(p.user_id), **stu},
        "reviewed_by_name": reviewer,
        "file_content_type": p.file_content_type,
        "file_url": file_url(p.file_storage_key),
        "line": None,
        "stop_name": "",
        "price_piasters": 0,
        "subscription_status": "cancelled",
    }
    if sub:
        route = await route_info(session, sub.line_id)
        stop = await stop_info(session, sub.stop_id, sub.line_id)
        out.update({
            "line": {"line_id": str(sub.line_id), "code": route.code if route else "", "name": route.name if route else ""},
            "stop_name": stop.name if stop else "",
            "price_piasters": sub.price_piasters,
            "subscription_status": sub.status.value,
        })
        if detail:
            others = (await session.scalars(select(Payment).where(Payment.subscription_id == sub.id, Payment.id != p.id))).all()
            out["other_payments"] = [payment_out(item) for item in others]
    return out


async def admin_list_payments(
    session: AsyncSession, status: Optional[str], q: Optional[str], page: int, page_size: int
) -> dict:
    base = select(Payment)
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
    items = [await admin_payment_out(session, p) for p in rows]
    return {
        "items": items,
        "total": total,
        "counts": {s.value: counts.get(s, 0) for s in PaymentStatus},
    }


async def admin_get_payment(session: AsyncSession, payment_id: uuid.UUID) -> dict:
    q = (
        select(Payment)
        .options(selectinload(Payment.subscription).selectinload(Subscription.payments))
        .where(Payment.id == payment_id)
    )
    p = await session.scalar(q)
    if not p:
        raise err(404, "NOT_FOUND")
    return await admin_payment_out(session, p, detail=True)


async def admin_decide_payment(
    session: AsyncSession, user: CurrentUser, payment_id: uuid.UUID, body: PaymentDecisionIn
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
    account = await session.get(Account, p.user_id)
    free_employee_request = bool(
        account and account.role == "employee" and p.amount_piasters == 0
        and p.method == PaymentMethod.card_at_office
        and p.subscription.price_piasters == 0
        and p.subscription.status == SubscriptionStatus.payment_review
    )
    if user.role == "transport_admin" and not free_employee_request:
        raise err(403, "FORBIDDEN")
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
        if free_employee_request:
            sub.status = SubscriptionStatus.cancelled
            sub.cancelled_at = now
            sub.reserved_until = None
        else:
            sub.status = SubscriptionStatus.reserved
            sub.reserved_until = now + HOLD_DURATION
        action, event = "payment_rejected", "payment_rejected"

    if body.decision == "approve":
        notify(session, p.user_id, "payment_approved", "تم قبول الدفع", f"تم قبول إيصال الدفع رقم {p.reference_number} وأصبح اشتراكك ساريًا.", "card")
    else:
        notify(session, p.user_id, "payment_rejected", "تم رفض إيصال الدفع", f"تم رفض الإيصال رقم {p.reference_number}: {p.rejection_reason}. ارفع إيصالًا صحيحًا قبل انتهاء الحجز.", "payment")
    await record_audit(session, user.id, action, "payments", str(p.id), p.reference_number)
    await session.commit()
    await emit_event(session, "notification.new", {"user_id": str(p.user_id), "kind": event})
    return await admin_payment_out(session, p, detail=True)


async def admin_awaiting_booking(session: AsyncSession, identifier: str, viewer_role: str) -> dict:
    await expire_stale_holds(session)
    sid = await user_by_identifier(session, identifier)
    if not sid:
        raise err(404, "STUDENT_NOT_FOUND")
    account = await session.get(Account, sid)
    if viewer_role == "transport_admin" and (not account or account.role != "employee"):
        raise err(403, "FORBIDDEN")
    statuses = [] if viewer_role == "transport_admin" else [Subscription.status == SubscriptionStatus.reserved]
    if account and account.role == "employee":
        pending_free_payment = select(Payment.id).where(
            Payment.subscription_id == Subscription.id,
            Payment.status == PaymentStatus.pending_review,
            Payment.amount_piasters == 0,
            Payment.method == PaymentMethod.card_at_office,
        ).exists()
        statuses.append(
            (Subscription.status == SubscriptionStatus.payment_review)
            & (Subscription.price_piasters == 0)
            & pending_free_payment
        )
    q = (
        select(Subscription)
        .options(selectinload(Subscription.term), selectinload(Subscription.payments))
        .where(Subscription.user_id == sid, or_(*statuses))
        .limit(1)
    )
    sub = await session.scalar(q)
    if not sub:
        raise err(409, "NOT_AWAITING_PAYMENT")
    out = await subscription_out(session, sub)
    out["student"] = {"student_id": str(sid), **(await user_basic(session, sid))}
    return out


async def admin_office_payment(session: AsyncSession, user: CurrentUser, body: OfficePaymentIn) -> dict:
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
    if body.paid_on > cairo_today() or body.paid_on < sub.created_at.astimezone(CAIRO).date() - PAID_BEFORE_BOOKING_GRACE:
        raise err(422, "VALIDATION_ERROR", "paid_on must be between the booking day and today")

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
    notify(session, sub.user_id, "payment_approved", "تم تسجيل الدفع", f"سجّل مكتب المالية دفعتك رقم {body.reference_number} وأصبح اشتراكك ساريًا.", "card")
    await record_audit(session, user.id, "office_payment", "payments", str(sub.id), body.reference_number)
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise err(409, "RECEIPT_ALREADY_USED")
    await emit_event(session, "notification.new", {"user_id": str(sub.user_id), "kind": "payment_approved"})
    return await admin_get_payment(session, p.id)


# =============================================================================
# 5C. DIGITAL CARD (Ed25519-Signed QR, 30s TTL)
# =============================================================================
_card_key: Optional[Ed25519PrivateKey] = None


def _card_seed(raw: str) -> bytes:
    """32 private-key bytes from CARD_ED25519_PRIVATE_KEY: base64 of 32 bytes, or else any
    secret string (such as a host-generated random value), hashed to 32 bytes."""
    try:
        seed = base64.b64decode(raw, validate=True)
    except ValueError:
        seed = b""
    return seed if len(seed) == 32 else hashlib.sha256(raw.encode()).digest()


def _signing_key() -> Ed25519PrivateKey:
    global _card_key
    if _card_key is None:
        raw = os.getenv("CARD_ED25519_PRIVATE_KEY")
        if raw:
            _card_key = Ed25519PrivateKey.from_private_bytes(_card_seed(raw))
        else:
            log.warning("CARD_ED25519_PRIVATE_KEY not set - using ephemeral dev key")
            _card_key = Ed25519PrivateKey.generate()
    return _card_key


def _b64u(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _b64u_decode(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def issue_card_token(user_id: uuid.UUID, sub_id: uuid.UUID, line_id: uuid.UUID) -> tuple[str, datetime]:
    now = utcnow()
    exp = now + CARD_TTL
    payload = json.dumps(
        {
            "v": 1,
            "sid": str(user_id),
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
    """
    دالة مشتركة يستدعيها نبيل في /trips/{id}/scan:
    تتحقق من التوقيع الرقمي + مدة الـ 30 ثانية + أن الاشتراك active و end_date >= today.
    """
    try:
        prefix, p64, s64 = token.split(".")
        if prefix != CARD_PREFIX:
            raise ValueError
        payload = _b64u_decode(p64)
        _signing_key().public_key().verify(_b64u_decode(s64), payload)
        data = json.loads(payload)
        user_id, sub_id = uuid.UUID(data["sid"]), uuid.UUID(data["sub"])
        exp = int(data["exp"])
        jti = str(data["jti"])
    except (ValueError, KeyError, InvalidSignature, binascii.Error, json.JSONDecodeError):
        raise err(400, "CARD_INVALID")

    if utcnow().timestamp() > exp:
        raise err(400, "CARD_EXPIRED")

    sub = await session.get(Subscription, sub_id)
    if not sub or sub.user_id != user_id or sub.status != SubscriptionStatus.active:
        raise err(400, "CARD_INVALID")
    if sub.end_date and sub.end_date < cairo_today():
        raise err(400, "CARD_EXPIRED")

    eff = await get_effective_route(session, user_id)
    effective_line_id = eff[0] if eff else sub.line_id
    return {"user_id": user_id, "subscription_id": sub_id, "line_id": effective_line_id, "jti": jti, "exp": exp}


async def my_card(session: AsyncSession, user_id: uuid.UUID) -> dict:
    await expire_stale_holds(session)
    sub = await active_subscription(session, user_id)
    if not sub:
        raise err(403, "NOT_SUBSCRIBED")
    eff = await get_effective_route(session, user_id)
    line_id, stop_id = eff or (sub.line_id, sub.stop_id)
    route = await route_info(session, line_id)
    stop = await stop_info(session, stop_id, line_id)
    token, exp = issue_card_token(user_id, sub.id, line_id)
    return {
        "card_id": str(sub.id),
        "student": {
            "name": (await user_basic(session, user_id))["name"],
            "identifier": (await user_basic(session, user_id))["identifier"],
            "faculty": (await user_basic(session, user_id)).get("faculty"),
            "level": (await user_basic(session, user_id)).get("level"),
            "photo_url": None,
        },
        "line": {"line_id": str(line_id), "code": route.code if route else "", "name": route.name if route else ""},
        "stop": {"name": stop.name if stop else "", "pickup_time": hhmm(stop.pickup_time) if stop else None},
        "term_name": term_label(sub.term.name) if sub.term else "الترم الحالي",
        "valid_until": sub.end_date,
        "qr": {"token": token, "expires_at": exp},
    }


# =============================================================================
# 5D. STUDENT & PARENT REQUESTS + OFFICE QUEUE
# =============================================================================
def _title(kind: RequestKind, lang: str) -> str:
    ar, en = REQUEST_TITLES[kind.value]
    return en if lang == "en" else ar


COMPLAINT_CATEGORY_EN = {
    "driver_behaviour": "Driver behaviour", "delay": "Delay", "bus_condition": "Bus condition",
    "crowding": "Crowding", "safety": "Safety", "payment": "Payment", "other": "Other",
}


def _row_title(r: Request, lang: str) -> str:
    """A complaint's row says what it is about: 'Complaint · Delay'."""
    base = _title(r.kind, lang)
    if r.kind != RequestKind.complaint or not getattr(r, "category", None):
        return base
    cat = r.category.value if hasattr(r.category, "value") else str(r.category)
    label = (COMPLAINT_CATEGORY_EN if lang == "en" else COMPLAINT_CATEGORY_AR).get(cat)
    return f"{base} · {label}" if label else base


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


def _timeline_actor(by: "RequestActor") -> str:
    """Map stored actors onto the contract's five: HSE is the safety desk, registration acts for the office."""
    if by == RequestActor.hse:
        return "safety"
    return by.value if by.value in {"student", "guardian", "transport_office", "finance"} else "transport_office"


async def request_out(session: AsyncSession, r: Request, lang: str = "ar") -> dict:
    timeline = [
        {"status": e.status.value, "at": e.at, "by": _timeline_actor(e.by), "note": e.note}
        for e in (r.events or [])
    ]
    # Resolving straight from "submitted" logs the opening step with the reply's note too: show the note once, on the reply.
    for i, step in enumerate(timeline):
        if step["note"] and any(later["note"] == step["note"] for later in timeline[i + 1:]):
            step["note"] = None
    if not timeline:
        # Rows created outside the request endpoints (seed, imports) have no events: the contract needs at least "submitted".
        opened = r.status if r.status in {RequestStatus.submitted, RequestStatus.awaiting_guardian} else RequestStatus.submitted
        timeline.append({"status": opened.value, "at": r.created_at, "by": "student", "note": None})
        if r.status != opened:
            timeline.append({"status": r.status.value, "at": r.updated_at or r.created_at, "by": "transport_office", "note": None})
    details: dict = {}
    if r.kind == RequestKind.change_line:
        sub = await session.get(Subscription, r.subscription_id) if r.subscription_id else None
        source = await route_info(session, sub.line_id) if sub else None
        target = await route_info(session, r.target_line_id) if r.target_line_id else None
        stop = await stop_info(session, r.target_stop_id, r.target_line_id) if r.target_stop_id and r.target_line_id else None
        details = {
            "from_line": {"line_id": str(sub.line_id) if sub else "", "code": source.code if source else "", "name": source.name if source else ""},
            "to_line": {"line_id": str(r.target_line_id) if r.target_line_id else "", "code": target.code if target else "", "name": target.name if target else ""},
            "to_stop": {"stop_id": str(r.target_stop_id) if r.target_stop_id else "", "name": stop.name if stop else ""},
            "duration": r.duration.value if r.duration else "permanent",
            "starts_on": r.starts_on or r.created_at.date(), "ends_on": r.ends_on,
            "reason": r.description or "", "student_phone": r.student_phone or "",
            "guardian_name": r.guardian_name or "", "guardian_phone": r.guardian_phone or "",
        }
    elif r.kind == RequestKind.refund:
        paid = await paid_piasters(session, await session.get(Subscription, r.subscription_id)) if r.subscription_id else 0
        details = {
            "subscription_id": str(r.subscription_id or ""), "reason": r.refund_reason.value if r.refund_reason else "standard",
            "explanation": r.description or "", "paid_piasters": paid,
            "deduction_percent": r.deduction_percent or 0,
            "estimated_refund_piasters": r.estimated_refund_piasters,
            "approved_refund_piasters": r.approved_refund_piasters,
            "guardian_name": r.guardian_name or "", "guardian_phone": r.guardian_phone or "",
            "attachments": [{"attachment_id": str(a.id), "file_name": a.file_name, "content_type": a.content_type, "size_bytes": a.size_bytes, "url": file_url(a.storage_key)} for a in (r.attachments or [])],
        }
    elif r.kind == RequestKind.complaint:
        route = await route_info(session, r.line_id) if r.line_id else None
        details = {
            "category": r.category.value if r.category else "other",
            "line": {"line_id": str(r.line_id), "code": route.code if route else "", "name": route.name if route else ""} if r.line_id else None,
            "happened_on": r.happened_on or r.created_at.date(), "description": r.description or "",
            "attachments": [{"attachment_id": str(a.id), "file_name": a.file_name, "content_type": a.content_type, "size_bytes": a.size_bytes, "url": file_url(a.storage_key)} for a in (r.attachments or [])],
        }
    else:
        sub = await session.get(Subscription, r.subscription_id) if r.subscription_id else None
        route = await route_info(session, sub.line_id) if sub else None
        student = await user_basic(session, r.student_id)
        permit = r.permit_details or {}
        details = {
            "student_name": student["name"], "university_id": student["identifier"], "faculty": student.get("faculty"), "level": student.get("level"),
            "line": {"line_id": str(sub.line_id) if sub else "", "code": route.code if route else "", "name": route.name if route else ""},
            "bus_type": "minibus", "driver_name": None, "driver_phone": None,
            "material": permit.get("material", r.description or "غير محدد"), "dimensions": permit.get("dimensions", r.model_dimensions or "غير محدد"),
            "purpose": permit.get("purpose", "other"), "purpose_other": permit.get("purpose_other"),
            "destination": permit.get("destination", "غير محدد"), "entry_date": permit.get("entry_date", r.starts_on or r.created_at.date()),
            "entry_time": str(permit.get("entry_time", "00:00"))[:5], "exit_date": permit.get("exit_date", r.ends_on or r.created_at.date()),
            "exit_time": str(permit.get("exit_time", "00:00"))[:5], "supervisor_name": permit.get("supervisor_name", "غير محدد"),
        }
    return {
        "request_id": str(r.id), "reference": r.reference, "status": r.status.value,
        "submitted_at": r.created_at, "updated_at": r.updated_at, "timeline": timeline,
        "kind": "line_change" if r.kind == RequestKind.change_line else r.kind.value, "details": details,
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


def _save_attachments(session: AsyncSession, r: Request, files: list[ReceiptFileIn], allowed: set[str]) -> None:
    if len(files) > MAX_ATTACHMENTS:
        raise err(422, "VALIDATION_ERROR", f"At most {MAX_ATTACHMENTS} files allowed")
    for f in files:
        data = decode_file(f, allowed)
        r.attachments.append(
            RequestAttachment(
                file_name=f.file_name,
                content_type=f.content_type,
                size_bytes=len(data),
                storage_key=store_file(session, data, f.content_type),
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
    if r.status == RequestStatus.awaiting_guardian and r.guardian_user_id:
        who = (await user_basic(session, r.student_id))["name"]
        what = REQUEST_TITLES[r.kind.value][0]
        notify(session, r.guardian_user_id, "approval_needed", "طلب ينتظر موافقتك", f"أرسل {who} {what} رقم {r.reference}، ولا يُراجَع قبل موافقتك.", "approvals")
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
    sub = await active_subscription(session, student_id)
    paid = await paid_piasters(session, sub) if sub else None
    ded = deduction_for(today)
    term_name = term_label(sub.term.name) if sub and sub.term else "الترم الحالي"
    return {
        "term_name": term_name,
        "windows": [{"from": s["from"], "to": s["to"], "deduction_percent": s["deduction_percent"]} for s in REFUND_SCHEDULE],
        "today_deduction_percent": ded,
        "paid_piasters": paid,
        "subscription_id": str(sub.id) if sub else None,
        "payout_days": PAYOUT_DAYS,
        "processing_days": PROCESSING_DAYS,
    }


def _is_weekend(d: Optional[date]) -> bool:
    """Friday and Saturday: the university and its buses are closed, so no student request names them."""
    return d is not None and d.weekday() in (4, 5)


async def create_line_change(session: AsyncSession, user: CurrentUser, body: LineChangeIn, lang: str) -> dict:
    sub = await active_subscription(session, user.id)
    if not sub:
        raise err(409, "NO_ACTIVE_SUBSCRIPTION")
    await _assert_none_open(session, user.id, RequestKind.change_line)
    if body.line_id == sub.line_id:
        raise err(422, "SAME_LINE")
    if not await route_info(session, body.line_id):
        raise err(404, "LINE_NOT_FOUND")
    if not await stop_info(session, body.stop_id, body.line_id):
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
    if _is_weekend(body.starts_on) or (body.duration == LineChangeDuration.temporary and _is_weekend(body.ends_on)):
        raise err(422, "DATE_ON_WEEKEND")

    guardian_user = await guardian_user_for(session, user.id)
    first_status = RequestStatus.awaiting_guardian if guardian_user else RequestStatus.submitted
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
        guardian_consent=True,
        guardian_user_id=guardian_user,
        status=first_status,
    )
    _add_event(r, first_status, RequestActor.student, user.id)
    return await _commit_new_request(session, r, lang)


async def create_refund(session: AsyncSession, user: CurrentUser, body: RefundIn, lang: str) -> dict:
    sub = await active_subscription(session, user.id)
    if not sub or sub.id != body.subscription_id:
        raise err(409, "NO_ACTIVE_SUBSCRIPTION")
    paid = await paid_piasters(session, sub)
    if paid <= 0:
        raise err(409, "NO_ACTIVE_SUBSCRIPTION")
    await _assert_none_open(session, user.id, RequestKind.refund)

    ded, estimated = deduction_for(cairo_today()), None
    if body.reason == RefundReason.standard:
        if ded >= 100:
            raise err(422, "REFUND_WINDOW_CLOSED")
        estimated = (paid * (100 - ded)) // 100
    elif not body.documents:
        raise err(422, "DOCUMENTS_REQUIRED")

    guardian_user = await guardian_user_for(session, user.id)
    if guardian_user:
        guardian_account = await session.get(Account, guardian_user)
        if not guardian_account or guardian_account.phone != body.guardian_phone:
            raise err(422, "GUARDIAN_MISMATCH")
        if not body.guardian_consent:
            raise err(422, "GUARDIAN_CONSENT_REQUIRED")
        first_status = RequestStatus.awaiting_guardian
    else:
        # Finance reviews the request directly and contacts the guardian offline.
        first_status = RequestStatus.submitted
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
        guardian_user_id=guardian_user,
        status=first_status,
    )
    _save_attachments(session, r, body.documents, ALLOWED_RECEIPT_TYPES)
    _add_event(r, first_status, RequestActor.student, user.id)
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

    term = await current_term(session)
    if body.happened_on > cairo_today() or body.happened_on < term.starts_on:
        raise err(422, "INVALID_DATES")
    if _is_weekend(body.happened_on):
        raise err(422, "DATE_ON_WEEKEND")
    if body.line_id and not await route_info(session, body.line_id):
        raise err(404, "LINE_NOT_FOUND")
    # The contract lets a student file several complaints at once (only line change, refund and permit are one at a time).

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
    _save_attachments(session, r, body.attachments, ALLOWED_PHOTO_TYPES | ALLOWED_RECEIPT_TYPES)
    _add_event(r, RequestStatus.submitted, RequestActor.student, user.id)
    return await _commit_new_request(session, r, lang)


async def create_model_permit(session: AsyncSession, user: CurrentUser, body: ModelPermitIn, lang: str) -> dict:
    """تصريح مجسم (يُراجع مباشرة من إدارة النقل ولا يتطلب موافقة ولي أمر)."""
    sub = await active_subscription(session, user.id)
    if not sub:
        raise err(409, "NO_ACTIVE_SUBSCRIPTION")
    if body.entry_date < cairo_today() or body.exit_date < body.entry_date or (body.exit_date == body.entry_date and body.exit_time < body.entry_time):
        raise err(422, "INVALID_DATES")
    if _is_weekend(body.entry_date) or _is_weekend(body.exit_date):
        raise err(422, "DATE_ON_WEEKEND")
    await _assert_none_open(session, user.id, RequestKind.model_permit)

    r = Request(
        reference=await _next_reference(session),
        kind=RequestKind.model_permit,
        student_id=user.id,
        subscription_id=sub.id,
        language=lang,
        description=body.material,
        model_dimensions=body.dimensions,
        starts_on=body.entry_date,
        ends_on=body.exit_date,
        permit_details=body.model_dump(mode="json"),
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
async def parent_children(session: AsyncSession, guardian_id: uuid.UUID) -> dict:
    links = (await session.scalars(
        select(GuardianStudentLink).where(GuardianStudentLink.guardian_account_id == guardian_id)
    )).all()
    children = []
    for link in links:
        student_id = link.student_account_id
        student = await user_basic(session, student_id)
        subscription = await session.scalar(
            select(Subscription)
            .options(selectinload(Subscription.term), selectinload(Subscription.payments))
            .where(Subscription.user_id == student_id)
            .order_by(Subscription.created_at.desc()).limit(1)
        )
        route = await route_info(session, subscription.line_id) if subscription else None
        stop = await stop_info(session, subscription.stop_id, subscription.line_id) if subscription else None
        children.append({
            "student_id": str(student_id),
            "name": student["name"],
            "identifier": student["identifier"],
            "faculty": student.get("faculty"),
            "level": student.get("level"),
            "subscription": ({
                "status": subscription.status.value,
                "line": {"line_id": str(subscription.line_id), "code": route.code if route else "", "name": route.name if route else ""},
                "stop": {"name": stop.name if stop else "", "pickup_time": hhmm(stop.pickup_time) if stop else None},
            } if subscription else None),
        })
    return {"children": children}


async def parent_approvals(session: AsyncSession, guardian_id: uuid.UUID, lang: str) -> dict:
    q = (
        select(Request)
        .options(selectinload(Request.events), selectinload(Request.attachments))
        .where(
            Request.kind.in_([RequestKind.change_line, RequestKind.refund]),
            Request.guardian_user_id == guardian_id,
            or_(Request.status == RequestStatus.awaiting_guardian, Request.guardian_decided_at.is_not(None)),
        )
        .order_by(Request.created_at.desc())
    )
    rows = (await session.scalars(q)).all()
    approvals = []
    for r in rows:
        approvals.append(
            {
                "student_id": str(r.student_id),
                "student_name": (await user_basic(session, r.student_id))["name"],
                "request": await request_out(session, r, lang),
                "can_change_until": _change_window_end(r),
            }
        )
    return {"approvals": approvals}


async def parent_decide(
    session: AsyncSession, guardian: CurrentUser, request_id: uuid.UUID, approve: bool, body: GuardianDecisionIn, lang: str
) -> dict:
    q = (
        select(Request)
        .options(selectinload(Request.events), selectinload(Request.attachments))
        .where(Request.id == request_id)
        .with_for_update()
    )
    r = await session.scalar(q)
    if not r or r.kind not in (RequestKind.change_line, RequestKind.refund):
        raise err(404, "NOT_FOUND")
    if r.guardian_user_id != guardian.id:
        raise err(403, "NOT_YOUR_CHILD")
    if r.status != RequestStatus.awaiting_guardian and not _change_window_end(r):
        raise err(409, "NOT_AWAITING_GUARDIAN")
    if r.guardian_decision == GuardianDecision.approved and not _change_window_end(r):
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
    what = REQUEST_TITLES[r.kind.value][0]
    target, target_id = _request_link(r)
    notify(
        session, r.student_id, "request_update",
        "وافق ولي أمرك على طلبك" if approve else "رفض ولي أمرك طلبك",
        f"{what} رقم {r.reference}: " + ("انتقل إلى المكتب للمراجعة." if approve else "أُغلق الطلب برفض ولي الأمر."),
        target, target_id,
    )
    await session.commit()
    await emit_event(
        session,
        "notification.new",
        {"user_id": str(r.student_id), "kind": "request_update", "request_id": str(r.id)},
    )
    # Contract (parent.approveRequest / refuseRequest): the request itself, as the student sees it.
    return await request_out(session, r, lang)


# ---- Office Requests Queue ----------------------------------------------------------------------
OFFICE_KINDS = {
    "hse": lambda: Request.kind == RequestKind.model_permit,
    "finance": lambda: or_(
        Request.kind == RequestKind.refund,
        (Request.kind == RequestKind.complaint) & (Request.category == ComplaintCategory.payment),
    ),
    "transport_admin": lambda: or_(
        Request.kind.in_([RequestKind.change_line, RequestKind.model_permit]),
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
    if role == "hse":
        return r.kind == RequestKind.model_permit and r.status != RequestStatus.awaiting_guardian
    if role == "super_admin":
        return r.status != RequestStatus.awaiting_guardian
    is_fin = (r.kind == RequestKind.refund) or (r.kind == RequestKind.complaint and r.category == ComplaintCategory.payment)
    return (is_fin if role == "finance" else not is_fin) and r.status != RequestStatus.awaiting_guardian


def _stage(r: Request) -> str:
    return "new" if r.status == RequestStatus.submitted else "in_review" if r.status == RequestStatus.in_review else "closed"


def _allowed_actions(r: Request) -> list[str]:
    if r.status in (
        RequestStatus.approved,
        RequestStatus.rejected,
        RequestStatus.resolved,
        RequestStatus.withdrawn,
        RequestStatus.awaiting_guardian,
    ):
        return []
    end = ["resolve", "reject"] if r.kind == RequestKind.complaint else ["approve", "reject"]
    if r.kind == RequestKind.complaint and r.status == RequestStatus.in_review:
        end.append("forward")
    return (["open"] if r.status == RequestStatus.submitted else []) + end


async def admin_request_row(session: AsyncSession, r: Request, lang: str) -> dict:
    stu = await user_basic(session, r.student_id)
    handler = (await user_basic(session, r.handled_by))["name"] if r.handled_by else None
    return {
        "request_id": str(r.id),
        "reference": r.reference,
        "kind": "line_change" if r.kind == RequestKind.change_line else r.kind.value,
        "status": r.status.value,
        "stage": _stage(r),
        "title": _row_title(r, lang),
        "student": {"name": stu["name"], "identifier": stu["identifier"]},
        "received_at": r.created_at,
        "updated_at": r.updated_at,
        "handled_by_name": handler,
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
) -> dict:
    role_filter = OFFICE_KINDS[user.role]() if user.role in OFFICE_KINDS else None

    base = select(Request).where(Request.status.not_in((RequestStatus.awaiting_guardian, RequestStatus.withdrawn)))
    if role_filter is not None:
        base = base.where(role_filter)
    if kinds:
        kinds = ["change_line" if k == "line_change" else k for k in kinds]
        base = base.where(Request.kind.in_([RequestKind(k) for k in kinds if k in RequestKind._value2member_map_]))
    if stage in STAGE_STATUSES:
        base = base.where(Request.status.in_(STAGE_STATUSES[stage]))
    if q:
        ids = await _student_ids_matching(session, q)
        conds = [Request.reference.ilike(f"%{q}%")]
        if ids:
            conds.append(Request.student_id.in_(ids))
        base = base.where(or_(*conds))

    total = await session.scalar(select(func.count()).select_from(base.subquery()))
    rows = (
        await session.scalars(base.order_by(Request.created_at.desc()).limit(page_size).offset((page - 1) * page_size))
    ).all()

    counts_q = select(Request.status, func.count()).where(
        Request.status.in_([s for ss in STAGE_STATUSES.values() for s in ss])
    )
    if role_filter is not None:
        counts_q = counts_q.where(role_filter)
    if kinds:
        # The tabs count what the page lists: the same kinds, not every request of the office.
        counts_q = counts_q.where(Request.kind.in_([RequestKind(k) for k in kinds if k in RequestKind._value2member_map_]))
    counts_res = await session.execute(counts_q.group_by(Request.status))
    counts = dict(counts_res.all())

    items = [await admin_request_row(session, r, lang) for r in rows]
    return {
        "items": items,
        "total": total,
        "counts": {k: sum(counts.get(s, 0) for s in v) for k, v in STAGE_STATUSES.items()},
    }


async def _office_request(session: AsyncSession, user: CurrentUser, request_id: uuid.UUID, lock: bool = False) -> Request:
    q = (
        select(Request)
        .options(selectinload(Request.events), selectinload(Request.attachments))
        .where(Request.id == request_id)
    )
    r = await session.scalar(q.with_for_update() if lock else q)
    if not r or r.status == RequestStatus.awaiting_guardian:
        raise err(404, "NOT_FOUND")
    if not _office_visible(user.role, r):
        raise err(403, "FORBIDDEN")
    return r


async def admin_get_request(session: AsyncSession, user: CurrentUser, request_id: uuid.UUID, lang: str) -> dict:
    r = await _office_request(session, user, request_id)
    stu = await user_basic(session, r.student_id)
    sub = await session.get(Subscription, r.subscription_id) if r.subscription_id else None
    if sub is None:
        sub = await session.scalar(select(Subscription).where(Subscription.user_id == r.student_id)
            .order_by(Subscription.created_at.desc()).limit(1))
    sub_route = await route_info(session, sub.line_id) if sub else None
    sub_line = {"line_id": str(sub.line_id), "code": sub_route.code, "name": sub_route.name} if sub and sub_route else None
    seats = None
    if r.kind == RequestKind.change_line and r.target_line_id:
        t = await route_info(session, r.target_line_id)
        seats = max(t.capacity - (await seats_taken(session, r.target_line_id)), 0) if t else None

    from app.modules.community.models import ComplaintForward
    forward_rows = (await session.scalars(select(ComplaintForward).where(
        ComplaintForward.request_id == r.id
    ).order_by(ComplaintForward.created_at))).all()
    forwards = []
    for row in forward_rows:
        by_name = (await user_basic(session, row.forwarded_by))["name"]
        reply_by_name = (await user_basic(session, row.replied_by))["name"] if row.replied_by else ""
        forwards.append({"forward_id":str(row.id),"to":row.target_role,"note":row.note,
            "by_name":by_name,"at":row.created_at,
            "reply":{"note":row.reply,"by_name":reply_by_name,"at":row.replied_at} if row.replied_at else None})
    return {
        "request": await request_out(session, r, lang),
        "stage": _stage(r),
        "student": {"student_id": str(r.student_id), **stu, "phone": stu["phone"] or "",
            "line": sub_line, "subscription_status": sub.status.value if sub else None},
        "allowed_actions": _allowed_actions(r),
        "suggested_replies": SUGGESTED_REPLIES[r.language],
        "reply_language": r.language,
        "target_seats_available": seats,
        "handled_by_name": (await user_basic(session, r.handled_by))["name"] if r.handled_by else None,
        "forwards":forwards,
        "action_taken":bool(r.action_taken),
    }


async def apply_line_change(session: AsyncSession, r: Request) -> None:
    if r.duration == LineChangeDuration.permanent and r.applied_at is None and r.starts_on <= cairo_today():
        sub = await session.get(Subscription, r.subscription_id)
        if sub:
            sub.line_id = r.target_line_id
            sub.stop_id = r.target_stop_id
            r.applied_at = utcnow()


async def admin_act_on_request(
    session: AsyncSession, user: CurrentUser, request_id: uuid.UUID, body: RequestActionIn, lang: str
) -> dict:
    r = await _office_request(session, user, request_id, lock=True)
    if body.action not in _allowed_actions(r):
        if r.status in (RequestStatus.approved, RequestStatus.rejected, RequestStatus.resolved):
            raise err(409, "REQUEST_CLOSED")
        raise err(422, "ACTION_NOT_ALLOWED")

    actor = RequestActor.finance if user.role == "finance" else RequestActor.transport_office
    note = (body.note or "").strip() or None
    if body.action == "forward":
        if r.kind != RequestKind.complaint or user.role not in ("transport_admin", "super_admin"):
            raise err(422, "ACTION_NOT_ALLOWED")
        if r.status != RequestStatus.in_review:
            raise err(422, "ACTION_NOT_ALLOWED")
        if not body.forward_to:
            raise err(422, "FORWARD_TARGET_REQUIRED")
        if not note or len(note) < 5:
            raise err(422, "NOTE_REQUIRED")
        from app.modules.community.models import ComplaintForward, Notification

        existing = await session.scalar(
            select(ComplaintForward.id).where(
                ComplaintForward.request_id == r.id,
                ComplaintForward.target_role == body.forward_to,
            )
        )
        if existing:
            raise err(409, "ALREADY_FORWARDED")
        forward = ComplaintForward(
            request_id=r.id, forwarded_by=user.id,
            target_role=body.forward_to, note=note,
        )
        session.add(forward)
        if body.forward_to == "guardian":
            targets = [r.guardian_user_id] if r.guardian_user_id else []
        else:
            targets = list((await session.scalars(
                select(Account.id).where(Account.role == body.forward_to, Account.is_active.is_(True))
            )).all())
        for target_id in targets:
            session.add(Notification(
                account_id=target_id,
                kind="complaint_forwarded",
                title="شكوى محولة",
                body=f"{COMPLAINT_CATEGORY_AR.get(r.category.value, 'شكوى') if r.category else 'شكوى'}: {note}",
                link_target="complaint",
                link_id=str(r.id),
            ))
        await record_audit(session, user.id, "complaint_forwarded", "requests", r.reference, body.forward_to)
        await session.commit()
        return await admin_get_request(session, user, request_id, lang)
    if body.action in ("reject", "resolve") and (not note or len(note) < 5):
        raise err(422, "NOTE_REQUIRED")
    # "We took action" is optional: an office can answer a complaint and close it without acting.
    # When it is ticked, the guardian is told that action was taken (the office note, not the student's words).
    if body.action == "resolve" and r.kind == RequestKind.complaint:
        r.action_taken = body.action_taken is True
        guardian_id = await guardian_user_for(session, r.student_id) if r.action_taken else None
        if guardian_id:
            from app.modules.community.models import Notification

            session.add(Notification(
                account_id=guardian_id,
                kind="complaint_action",
                title="تم اتخاذ إجراء بشأن شكوى",
                body=note or "",
                link_target="complaint",
                link_id=str(r.id),
            ))

    if body.action == "open":
        new_status = RequestStatus.in_review
    elif body.action == "reject":
        new_status = RequestStatus.rejected
    elif body.action == "resolve":
        new_status = RequestStatus.resolved
    else:
        new_status = RequestStatus.approved
        sub = await session.get(Subscription, r.subscription_id)
        if r.kind == RequestKind.change_line:
            tgt = await route_info(session, r.target_line_id, lock=True)
            if not tgt or (await seats_taken(session, r.target_line_id)) >= tgt.capacity:
                raise err(409, "SEAT_UNAVAILABLE")
        elif r.kind == RequestKind.refund and sub:
            paid = await paid_piasters(session, sub)
            if r.refund_reason == RefundReason.standard:
                r.approved_refund_piasters = r.estimated_refund_piasters
            else:
                if body.refund_piasters is None or not (0 <= body.refund_piasters <= paid):
                    raise err(422, "REFUND_AMOUNT_INVALID")
                r.approved_refund_piasters = body.refund_piasters
            sub.status = SubscriptionStatus.cancelled
            sub.cancelled_at = utcnow()

    r.handled_by, r.handled_at = user.id, utcnow()
    _add_event(r, new_status, actor, user.id, note)
    if new_status == RequestStatus.approved and r.kind == RequestKind.change_line:
        await apply_line_change(session, r)

    status_label = "opened" if new_status == RequestStatus.in_review else new_status.value
    audit_act = f"request_{status_label}"
    notify_student_of_decision(session, r, new_status, note)
    await record_audit(session, user.id, audit_act, "requests", r.reference, note or "")
    await session.commit()
    await emit_event(
        session,
        "notification.new",
        {"user_id": str(r.student_id), "kind": "request_update", "request_id": str(r.id)},
    )
    return await admin_get_request(session, user, request_id, lang)


# =============================================================================
# 5E. VIOLATIONS SERVICE (Crew -> Student / Student Affairs / Transport Admin)
# =============================================================================
async def _violation_out(session: AsyncSession, v: Violation) -> dict:
    reporter = await user_basic(session, v.reported_by_id)
    student = await user_basic(session, v.student_id) if v.student_id else None
    route = await route_info(session, v.line_id) if v.line_id else None
    opener = (await user_basic(session, v.opened_by_id))["name"] if v.opened_by_id else None
    closer = (await user_basic(session, v.closed_by_id))["name"] if v.closed_by_id else None

    allowed = ["open", "close"] if v.status == ViolationStatus.submitted else (["close"] if v.status == ViolationStatus.under_review else [])
    return {
        "violation_id": str(v.id),
        "trip_id": str(v.trip_id) if v.trip_id else None,
        "line": ({"line_id": str(v.line_id), "code": route.code, "name": route.name} if route else None),
        "student": ({"student_id": str(v.student_id), "name": student["name"], "identifier": student["identifier"]} if v.student_id and student else None),
        "reported_by": {"name": reporter["name"], "role": "driver"},
        "rule": v.rule if v.rule in {
            "unapproved_model", "photographing", "bullying", "cleanliness", "smoking", "noise",
            "unsafe_boarding", "refused_id", "bad_language", "not_subscribed", "distracting_driver",
            "damage", "seating", "other",
        } else "other",
        "description": v.description,
        "photo_name": os.path.basename(v.photo_storage_key) if v.photo_storage_key else "",
        "status": v.status.value,
        "photo_url": file_url(v.photo_storage_key),
        "opened_by_name": opener,
        "decision": (
            {
                "outcome": v.outcome.value,
                "note": v.decision_note,
                "by_name": closer,
                "at": v.closed_at,
            }
            if v.status == ViolationStatus.closed and v.outcome
            else None
        ),
        "allowed_actions": allowed,
        "created_at": v.created_at,
    }


async def create_violation(session: AsyncSession, user: CurrentUser, body: ViolationIn) -> dict:
    student_id = None
    if body.student_identifier:
        student_id = await user_by_identifier(session, body.student_identifier)
        if not student_id:
            raise err(404, "STUDENT_NOT_FOUND")

    storage_key = None
    if body.photo:
        data = decode_file(body.photo, ALLOWED_PHOTO_TYPES)
        storage_key = store_file(session, data, body.photo.content_type)

    v = Violation(
        trip_id=body.trip_id,
        student_id=student_id,
        reported_by_id=user.id,
        rule=body.rule,
        description=body.description,
        photo_storage_key=storage_key,
    )
    session.add(v)
    await session.commit()
    await session.refresh(v)
    return await _violation_out(session, v)


async def my_violations(session: AsyncSession, user_id: uuid.UUID, is_crew: bool = False) -> dict:
    col = Violation.reported_by_id if is_crew else Violation.student_id
    rows = (await session.scalars(select(Violation).where(col == user_id).order_by(Violation.created_at.desc()))).all()
    items = [await _violation_out(session, v) for v in rows]
    return {"items": items, "total": len(items)}


async def admin_list_violations(
    session: AsyncSession, status: Optional[str], rule: Optional[str], q: Optional[str], page: int, page_size: int
) -> dict:
    base = select(Violation)
    if status:
        try:
            base = base.where(Violation.status == ViolationStatus(status))
        except ValueError:
            raise err(422, "VALIDATION_ERROR", "Unknown status")
    if rule:
        base = base.where(Violation.rule == rule)
    if q:
        ids = await _student_ids_matching(session, q)
        conds = [Violation.description.ilike(f"%{q}%")]
        if ids:
            conds.append(Violation.student_id.in_(ids))
        base = base.where(or_(*conds))

    total = await session.scalar(select(func.count()).select_from(base.subquery()))
    rows = (
        await session.scalars(base.order_by(Violation.created_at.desc()).limit(page_size).offset((page - 1) * page_size))
    ).all()
    counts_res = await session.execute(select(Violation.status, func.count()).group_by(Violation.status))
    counts = dict(counts_res.all())
    return {
        "items": [await _violation_out(session, v) for v in rows],
        "total": total,
        "counts": {s.value: counts.get(s, 0) for s in ViolationStatus},
    }


async def admin_act_violation(
    session: AsyncSession, user: CurrentUser, violation_id: uuid.UUID, body: ViolationActionIn
) -> dict:
    v = await session.scalar(select(Violation).where(Violation.id == violation_id).with_for_update())
    if not v:
        raise err(404, "NOT_FOUND")
    if v.status == ViolationStatus.closed:
        raise err(409, "VIOLATION_CLOSED")

    if body.action == "open":
        v.status = ViolationStatus.under_review
        v.opened_by_id = user.id
        await record_audit(session, user.id, "violation_opened", "violations", str(v.id), "")
    else:
        if not body.outcome or not body.note or len(body.note.strip()) < 5:
            raise err(422, "DECISION_REQUIRED", "Outcome and note (>= 5 chars) are required")
        v.status = ViolationStatus.closed
        v.outcome = body.outcome
        v.decision_note = body.note.strip()
        v.closed_by_id = user.id
        v.closed_at = utcnow()
        await record_audit(session, user.id, "violation_closed", "violations", str(v.id), v.outcome.value)
        if v.student_id and v.outcome in (ViolationOutcome.warning, ViolationOutcome.investigation):
            await emit_event(
                session,
                "notification.new",
                {"user_id": str(v.student_id), "kind": "violation_decision", "violation_id": str(v.id)},
            )

    await session.commit()
    return await _violation_out(session, v)


# =============================================================================
# 6. FASTAPI ROUTER (All Endpoints under /api/v1 when mounted by Muhammad Ali)
# =============================================================================
router = APIRouter(tags=["subscriptions-payments-requests"])
Db = Depends(get_db_session)

rider_only = require_roles("student", "employee")
student_only = require_roles("student")
parent_only = require_roles("parent")
crew_only = require_roles("driver", "supervisor")
finance_office = require_roles("finance", "super_admin")
booking_office = require_roles("transport_admin", "super_admin")
requests_office = require_roles("finance", "transport_admin", "super_admin", "hse")
violations_view_office = require_roles("student_affairs", "transport_admin", "super_admin")
violations_act_office = require_roles("student_affairs", "super_admin")

SAFE_STORAGE_KEY_RE = re.compile(r"^[a-f0-9]{32}(\.[a-zA-Z0-9]+)?$")


# ---- Uploaded Files Serving ---------------------------------------------------------------------
async def can_read_file(session: AsyncSession, user: CurrentUser, storage_key: str) -> bool:
    """A file is readable by its owner and by the offices that review that kind of record."""
    owner_id = await session.scalar(
        select(Subscription.user_id)
        .join(Payment, Payment.subscription_id == Subscription.id)
        .where(Payment.file_storage_key == storage_key)
        .limit(1)
    )
    if owner_id is not None:
        return owner_id == user.id or user.role in {"finance", "super_admin", "transport_admin"}

    request = await session.scalar(
        select(Request)
        .join(RequestAttachment, RequestAttachment.request_id == Request.id)
        .where(RequestAttachment.storage_key == storage_key)
        .limit(1)
    )
    if request is not None:
        if user.id in (request.student_id, request.guardian_user_id):
            return True
        # _office_visible assumes an office role, so check the role first.
        return user.role in {"finance", "transport_admin", "super_admin", "hse"} and _office_visible(user.role, request)

    fleet_paper = await session.scalar(text(
        "SELECT 1 FROM fleet_units WHERE :k IN (bus_license_photo_key, bus_photo_key, driver_photo_key, "
        "driver_license_photo_key) LIMIT 1"
    ), {"k": storage_key})
    if fleet_paper:
        # Driver IDs and photos: the transport office, the super admin and Abu El Hol who sent them.
        return user.role in {"transport_admin", "super_admin", "bus_company"}

    violation = await session.scalar(
        select(Violation).where(Violation.photo_storage_key == storage_key).limit(1)
    )
    if violation is not None:
        return (
            user.id in (violation.student_id, violation.reported_by_id)
            or user.role in {"student_affairs", "transport_admin", "super_admin"}
        )
    return False


@router.get("/files/{storage_key}")
async def api_get_uploaded_file(
    storage_key: str,
    session: AsyncSession = Db,
    user: CurrentUser = Depends(get_current_user),
):
    if not SAFE_STORAGE_KEY_RE.match(storage_key):
        raise err(400, "INVALID_FILE_KEY", "Invalid file key format")
    if not await can_read_file(session, user, storage_key):
        raise err(404, "FILE_NOT_FOUND", "Requested file not found")
    file_path = os.path.join(UPLOAD_DIR, storage_key)
    if os.path.isfile(file_path):
        media_type, _ = mimetypes.guess_type(file_path)
        return FileResponse(file_path, media_type=media_type or "application/octet-stream")
    stored = await session.get(StoredFile, storage_key)
    if stored is None:
        raise err(404, "FILE_NOT_FOUND", "Requested file not found")
    return Response(content=stored.data, media_type=stored.content_type)


# ---- Booking Window & Subscriptions -------------------------------------------------------------
@router.get("/booking-window")
async def api_get_booking_window(
    session: AsyncSession = Db,
    user: CurrentUser = Depends(require_roles("student", "employee", "transport_admin", "super_admin")),
):
    return await get_booking_window(session, is_admin=(user.role in {"transport_admin", "super_admin"}))


@router.put("/admin/booking-window")
async def api_put_booking_window(
    body: BookingWindowUpdateIn,
    session: AsyncSession = Db,
    user: CurrentUser = Depends(booking_office),
):
    return await update_booking_window(session, user, body)


@router.get("/subscriptions/me")
async def api_get_my_subscription(session: AsyncSession = Db, user: CurrentUser = Depends(rider_only)):
    return await my_subscription(session, user.id)


@router.post("/subscriptions", status_code=201)
async def api_post_subscription(
    body: SubscribeIn,
    session: AsyncSession = Db,
    user: CurrentUser = Depends(rider_only),
    key: Optional[str] = Depends(idempotency_key),
):
    return await run_idempotent(
        session, user.id, key, "POST /subscriptions", lambda: create_subscription(session, user.id, body)
    )


@router.post("/subscriptions/{subscription_id}/cancel")
async def api_post_cancel_subscription(
    subscription_id: uuid.UUID,
    session: AsyncSession = Db,
    user: CurrentUser = Depends(rider_only),
    key: Optional[str] = Depends(idempotency_key),
):
    return await run_idempotent(
        session, user.id, key, f"POST /subscriptions/{subscription_id}/cancel", lambda: cancel_subscription(session, user.id, subscription_id)
    )


# ---- Payments & Receipts ------------------------------------------------------------------------
@router.get("/payments/instructions")
async def api_get_payment_instructions(session: AsyncSession = Db, user: CurrentUser = Depends(student_only)):
    return await payment_instructions(session, user.id)


@router.get("/payments/me")
async def api_get_my_payments(session: AsyncSession = Db, user: CurrentUser = Depends(student_only)):
    return await my_payments(session, user.id)


@router.post("/payments/receipt", status_code=201)
async def api_post_receipt(
    body: ReceiptIn,
    session: AsyncSession = Db,
    user: CurrentUser = Depends(student_only),
    key: Optional[str] = Depends(idempotency_key),
):
    return await run_idempotent(
        session, user.id, key, "POST /payments/receipt", lambda: submit_receipt(session, user.id, body)
    )


# ---- Digital Card -------------------------------------------------------------------------------
@router.get("/card/me")
async def api_get_my_card(session: AsyncSession = Db, user: CurrentUser = Depends(rider_only)):
    return await my_card(session, user.id)


# ---- Student Requests ---------------------------------------------------------------------------
@router.get("/requests/me")
async def api_get_my_requests(
    kind: Optional[str] = None,
    session: AsyncSession = Db,
    lang: str = Depends(get_lang),
    user: CurrentUser = Depends(rider_only),
):
    return await my_requests(session, user.id, kind, lang)


@router.get("/requests/refund-policy")
async def api_get_refund_policy(session: AsyncSession = Db, user: CurrentUser = Depends(student_only)):
    return await refund_policy(session, user.id)


@router.get("/requests/{request_id}")
async def api_get_request(
    request_id: uuid.UUID,
    session: AsyncSession = Db,
    lang: str = Depends(get_lang),
    user: CurrentUser = Depends(rider_only),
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
        session, user.id, key, "POST /requests/line-change", lambda: create_line_change(session, user, body, lang)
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
        session, user.id, key, "POST /requests/refund", lambda: create_refund(session, user, body, lang)
    )


@router.post("/requests/complaint", status_code=201)
async def api_post_complaint(
    body: ComplaintIn,
    session: AsyncSession = Db,
    lang: str = Depends(get_lang),
    user: CurrentUser = Depends(rider_only),
    key: Optional[str] = Depends(idempotency_key),
):
    return await run_idempotent(
        session, user.id, key, "POST /requests/complaint", lambda: create_complaint(session, user, body, lang)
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
        session, user.id, key, "POST /requests/model-permit", lambda: create_model_permit(session, user, body, lang)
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
        session, user.id, key, f"POST /requests/{request_id}/withdraw", lambda: withdraw_request(session, user.id, request_id, lang)
    )


def _change_window_end(request: Request) -> Optional[datetime]:
    """Approved parent decisions may be changed for ten minutes; refusal is final."""
    if request.guardian_decision != GuardianDecision.approved or not request.guardian_decided_at:
        return None
    return request.guardian_decided_at + GUARDIAN_CHANGE_WINDOW


# ---- Parent Children & Approvals ----------------------------------------------------------------
@router.get("/parent/children")
async def api_get_parent_children(session: AsyncSession = Db, user: CurrentUser = Depends(parent_only)):
    return await parent_children(session, user.id)


@router.get("/parent/approvals")
async def api_get_parent_approvals(
    session: AsyncSession = Db, lang: str = Depends(get_lang), user: CurrentUser = Depends(parent_only)
):
    return await parent_approvals(session, user.id, lang)


@router.post("/parent/approvals/{request_id}/approve")
async def api_post_parent_approve(
    request_id: uuid.UUID,
    body: GuardianDecisionIn,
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
    body: GuardianDecisionIn,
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


# ---- Finance Office Endpoints -------------------------------------------------------------------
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
    payment_id: uuid.UUID, session: AsyncSession = Db, user: CurrentUser = Depends(finance_office)
):
    return await admin_get_payment(session, payment_id)


@router.patch("/admin/payments/{payment_id}")
async def api_patch_admin_payment(
    payment_id: uuid.UUID,
    body: PaymentDecisionIn,
    session: AsyncSession = Db,
    user: CurrentUser = Depends(require_roles("finance", "super_admin", "transport_admin")),
):
    return await admin_decide_payment(session, user, payment_id, body)


@router.get("/admin/bookings/awaiting-payment")
async def api_get_awaiting_booking(
    identifier: str, session: AsyncSession = Db, user: CurrentUser = Depends(require_roles("finance", "super_admin", "transport_admin"))
):
    return await admin_awaiting_booking(session, identifier, user.role)


@router.post("/admin/payments/office", status_code=201)
async def api_post_office_payment(
    body: OfficePaymentIn,
    session: AsyncSession = Db,
    user: CurrentUser = Depends(finance_office),
    key: Optional[str] = Depends(idempotency_key),
):
    return await run_idempotent(
        session, user.id, key, "POST /admin/payments/office", lambda: admin_office_payment(session, user, body)
    )


# ---- Office Requests Queue ----------------------------------------------------------------------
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


@router.patch("/admin/requests/{request_id}", dependencies=[Depends(require_same_origin)])
async def api_patch_admin_request(
    request_id: uuid.UUID,
    body: RequestActionIn,
    idempotency_key: str = Header(alias="Idempotency-Key", min_length=1),
    session: AsyncSession = Db,
    lang: str = Depends(get_lang),
    user: CurrentUser = Depends(requests_office),
):
    return await admin_act_on_request(session, user, request_id, body, lang)


# ---- Violations Endpoints -----------------------------------------------------------------------
@router.post("/violations", status_code=201)
async def api_post_violation(
    body: ViolationIn,
    session: AsyncSession = Db,
    user: CurrentUser = Depends(crew_only),
    key: Optional[str] = Depends(idempotency_key),
):
    return await run_idempotent(
        session, user.id, key, "POST /violations", lambda: create_violation(session, user, body)
    )


@router.get("/violations/mine")
async def api_get_my_violations(
    session: AsyncSession = Db,
    user: CurrentUser = Depends(require_roles("student", "driver", "supervisor")),
):
    return await my_violations(session, user.id, is_crew=(user.role in ("driver", "supervisor")))


@router.get("/admin/violations")
async def api_get_admin_violations(
    status: Optional[str] = None,
    rule: Optional[str] = None,
    q: Optional[str] = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    session: AsyncSession = Db,
    user: CurrentUser = Depends(violations_view_office),
):
    return await admin_list_violations(session, status, rule, q, page, page_size)


@router.get("/admin/violations/{violation_id}")
async def api_get_admin_violation(
    violation_id: uuid.UUID,
    session: AsyncSession = Db,
    user: CurrentUser = Depends(violations_view_office),
):
    v = await session.get(Violation, violation_id)
    if not v:
        raise err(404, "NOT_FOUND")
    return await _violation_out(session, v)


@router.patch("/admin/violations/{violation_id}")
async def api_patch_admin_violation(
    violation_id: uuid.UUID,
    body: ViolationActionIn,
    session: AsyncSession = Db,
    user: CurrentUser = Depends(violations_act_office),
):
    return await admin_act_violation(session, user, violation_id, body)
