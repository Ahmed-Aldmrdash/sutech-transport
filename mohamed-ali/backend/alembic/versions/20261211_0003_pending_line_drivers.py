"""Allow line creation before bus-company license details are available.

Revision ID: 20261211_0003
Revises: 20261211_0002
"""
from __future__ import annotations

from alembic import op
from sqlalchemy import Date, String, text

revision = "20261211_0003"
down_revision = "20261211_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column("drivers", "license_number", existing_type=String(length=50), nullable=True)
    op.alter_column("drivers", "license_expires_on", existing_type=Date(), nullable=True)


def downgrade() -> None:
    bind = op.get_bind()
    incomplete = bind.execute(text(
        "SELECT EXISTS (SELECT 1 FROM drivers WHERE license_number IS NULL OR license_expires_on IS NULL)"
    )).scalar()
    if incomplete:
        raise RuntimeError("Cannot downgrade while drivers have unverified license details")
    op.alter_column("drivers", "license_number", existing_type=String(length=50), nullable=False)
    op.alter_column("drivers", "license_expires_on", existing_type=Date(), nullable=False)
