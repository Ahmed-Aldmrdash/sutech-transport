from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import BigInteger, DateTime, ForeignKey, Index, Identity, Text, func
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.common.models import BaseModel


class ChatHistory(BaseModel):
    """سجل محادثات الطالب مع المساعد الذكي (Stateless AI Service -> Stateful DB History)."""

    __tablename__ = "chat_history"

    student_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("auth_accounts.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    user_question: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )
    ai_response: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )


class AssistantRateEvent(BaseModel):
    """Persisted sliding-window limiter rows shared across application workers."""

    __tablename__ = "assistant_rate_events"
    __table_args__ = (Index("ix_assistant_rate_events_student_time", "student_id", "requested_at"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    student_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    requested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.clock_timestamp()
    )
