from __future__ import annotations
from datetime import date, datetime
from uuid import UUID
from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Index, Integer, String, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column
from app.common.models import BaseModel

class Announcement(BaseModel):
    __tablename__ = "announcements"
    kind: Mapped[str] = mapped_column(String(24), nullable=False, index=True)
    line_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("lines.id", ondelete="SET NULL"))
    title_ar: Mapped[str] = mapped_column(String(120), nullable=False)
    title_en: Mapped[str] = mapped_column(String(120), nullable=False)
    body_ar: Mapped[str] = mapped_column(String(1000), nullable=False)
    body_en: Mapped[str] = mapped_column(String(1000), nullable=False)
    published_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    published_by: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("auth_accounts.id"), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")

class Notification(BaseModel):
    __tablename__ = "notifications"
    __table_args__ = (Index("ix_notifications_account_created", "account_id", "created_at"),)
    account_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("auth_accounts.id", ondelete="CASCADE"), nullable=False)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    body: Mapped[str] = mapped_column(String(1000), nullable=False)
    link_target: Mapped[str | None] = mapped_column(String(32))
    link_id: Mapped[str | None] = mapped_column(String(64))
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

class DisciplineRecord(BaseModel):
    __tablename__ = "discipline_records"
    __table_args__ = (Index("ix_discipline_student_created", "student_id", "created_at"),)
    student_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("auth_accounts.id", ondelete="CASCADE"), nullable=False)
    action: Mapped[str] = mapped_column(String(16), nullable=False)
    reason: Mapped[str] = mapped_column(String(300), nullable=False)
    starts_on: Mapped[date] = mapped_column(Date, nullable=False, default=date.today)
    ends_on: Mapped[date | None] = mapped_column(Date)
    created_by: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("auth_accounts.id"), nullable=False)
    lifted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lifted_by: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("auth_accounts.id"))
    lift_note: Mapped[str | None] = mapped_column(String(300))

class EventRegistrationWindow(BaseModel):
    __tablename__ = "event_registration_windows"
    __table_args__ = (UniqueConstraint("event_id", name="uq_event_registration_window_event"),)
    event_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("bus_event_requests.id", ondelete="CASCADE"), nullable=False)
    opens_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    closes_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    places: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")
    is_open: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    closed_reason: Mapped[str | None] = mapped_column(String(32))

class EventStudentRegistration(BaseModel):
    __tablename__ = "event_student_registrations"
    __table_args__ = (UniqueConstraint("event_id", "student_id", name="uq_event_student_registration"),)
    event_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("bus_event_requests.id", ondelete="CASCADE"), nullable=False, index=True)
    student_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("auth_accounts.id", ondelete="CASCADE"), nullable=False, index=True)
    note: Mapped[str | None] = mapped_column(String(500))
    phone: Mapped[str | None] = mapped_column(String(32))

class ComplaintForward(BaseModel):
    __tablename__ = "complaint_forwards"
    __table_args__ = (Index("ix_complaint_forwards_target_created", "target_role", "created_at"),)
    request_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("requests.id", ondelete="CASCADE"), nullable=False, index=True)
    forwarded_by: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("auth_accounts.id"), nullable=False)
    target_role: Mapped[str] = mapped_column(String(24), nullable=False)
    note: Mapped[str] = mapped_column(String(500), nullable=False)
    replied_by: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("auth_accounts.id"))
    reply: Mapped[str | None] = mapped_column(String(1000))
    replied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
