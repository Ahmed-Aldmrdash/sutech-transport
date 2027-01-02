"""Keep a database copy of every upload (hosts such as Railway wipe the disk on redeploy).

Revision ID: 20270102_0004
Revises: 20261211_0003
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20270102_0004"
down_revision = "20261211_0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # A fresh database already has it: the initial migration creates every model's table.
    if sa.inspect(op.get_bind()).has_table("stored_files"):
        return
    op.create_table(
        "stored_files",
        sa.Column("storage_key", sa.String(length=80), primary_key=True),
        sa.Column("content_type", sa.String(length=100), nullable=False),
        sa.Column("data", sa.LargeBinary(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )


def downgrade() -> None:
    op.drop_table("stored_files")
