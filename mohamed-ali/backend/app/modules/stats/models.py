"""Secretary General watchlist: students one office account follows (agreement: max 20 each).

Our own table, proposed to the migration owner (Ali). Both columns point at the real auth_accounts table.
`student_id` here is the student's Account.id. Whether the trips owner's rider rows use the same id is
not settled, so the rider status comes through RiderStatusProvider and not through a join.
"""
from __future__ import annotations

from uuid import UUID

from sqlalchemy import ForeignKey, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.common.models import BaseModel

WATCHLIST_LIMIT = 20


class SgWatchEntry(BaseModel):
    __tablename__ = "sg_watchlist"
    __table_args__ = (UniqueConstraint("follower_id", "student_id", name="uq_sg_watchlist_follower_student"),)

    follower_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("auth_accounts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    student_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("auth_accounts.id", ondelete="CASCADE"), nullable=False, index=True
    )
