import enum
import uuid
from datetime import date, datetime
from typing import Optional

from sqlalchemy import BigInteger, Boolean, Date, DateTime, ForeignKey, Integer, Sequence, String, Text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.modules.subscriptions.common import pg_enum, utcnow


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

    # Complaint fields
    category: Mapped[Optional[ComplaintCategory]] = mapped_column(
        pg_enum(ComplaintCategory, "complaint_category"), nullable=True
    )
    line_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    happened_on: Mapped[Optional[date]] = mapped_column(Date, nullable=True)

    # Model permit fields (تصريح المجسم)
    model_title: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    model_dimensions: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    permit_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)

    # Office handling
    handled_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    handled_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, index=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )

    events: Mapped[list["RequestEvent"]] = relationship(
        back_populates="request", order_by="RequestEvent.at", cascade="all, delete-orphan", lazy="selectin"
    )
    attachments: Mapped[list["RequestAttachment"]] = relationship(
        back_populates="request", cascade="all, delete-orphan", lazy="selectin"
    )


class RequestEvent(Base):
    __tablename__ = "request_events"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    request_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("requests.id"), nullable=False, index=True
    )
    status: Mapped[RequestStatus] = mapped_column(pg_enum(RequestStatus, "request_status"), nullable=False)
    by: Mapped[RequestActor] = mapped_column(pg_enum(RequestActor, "request_actor"), nullable=False)
    actor_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    request: Mapped["Request"] = relationship(back_populates="events")


class RequestAttachment(Base):
    __tablename__ = "request_attachments"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    request_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("requests.id"), nullable=False, index=True
    )
    file_name: Mapped[str] = mapped_column(String(255), nullable=False)
    content_type: Mapped[str] = mapped_column(String(100), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    storage_key: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    request: Mapped["Request"] = relationship(back_populates="attachments")
