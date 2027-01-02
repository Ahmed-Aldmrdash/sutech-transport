"""Student/driver imports, live push, GPS devices, missing foreign-key indexes.

- auth_accounts.email: the student's university e-mail from the registration sheet.
- push_subscriptions: one row per browser that allowed notifications (Web Push).
- app_settings: small server-generated values (the Web Push VAPID key pair).
- gps_devices: a tracker registered on a bus by the Transportation office (its secret is derived, never stored).
- Indexes on the 13 foreign keys Supabase flagged as unindexed.

Revision ID: 20270103_0006
Revises: 20270102_0005
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20270103_0006"
down_revision = "20270102_0005"
branch_labels = None
depends_on = None

UUID = postgresql.UUID(as_uuid=True)

FK_INDEXES = [
    ("announcements", "line_id"),
    ("announcements", "published_by"),
    ("complaint_forwards", "forwarded_by"),
    ("complaint_forwards", "replied_by"),
    ("discipline_records", "created_by"),
    ("discipline_records", "lifted_by"),
    ("fleet_units", "bus_id"),
    ("fleet_units", "driver_id"),
    ("sos_idempotency", "report_id"),
    ("trip_replacements", "new_bus_id"),
    ("trip_replacements", "new_driver_id"),
    ("trip_replacements", "old_bus_id"),
    ("trip_riders", "stop_id"),
]


def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def _has_column(table: str, column: str) -> bool:
    return column in {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    if not _has_column("auth_accounts", "email"):
        op.add_column("auth_accounts", sa.Column("email", sa.String(length=254), nullable=True))
        op.create_index("ix_auth_accounts_email", "auth_accounts", ["email"])

    if not _has_table("push_subscriptions"):
        op.create_table(
            "push_subscriptions",
            sa.Column("id", UUID, primary_key=True),
            sa.Column("account_id", UUID, sa.ForeignKey("auth_accounts.id", ondelete="CASCADE"), nullable=False, index=True),
            sa.Column("endpoint", sa.Text(), nullable=False, unique=True),
            sa.Column("p256dh", sa.String(length=255), nullable=False),
            sa.Column("auth", sa.String(length=255), nullable=False),
            sa.Column("user_agent", sa.String(length=255), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("last_success_at", sa.DateTime(timezone=True), nullable=True),
        )

    if not _has_table("app_settings"):
        op.create_table(
            "app_settings",
            sa.Column("key", sa.String(length=80), primary_key=True),
            sa.Column("value", sa.Text(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )

    if not _has_table("gps_devices"):
        op.create_table(
            "gps_devices",
            sa.Column("id", UUID, primary_key=True),
            sa.Column("device_id", sa.String(length=64), nullable=False, unique=True),
            sa.Column("bus_id", UUID, sa.ForeignKey("buses.id", ondelete="SET NULL"), nullable=True, index=True),
            sa.Column("label", sa.String(length=120), nullable=True),
            # The device secret is derived from a server key and this version; a new version revokes the old secret.
            sa.Column("key_version", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("created_by", UUID, sa.ForeignKey("auth_accounts.id", ondelete="SET NULL"), nullable=True, index=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("last_lat", sa.Float(), nullable=True),
            sa.Column("last_lng", sa.Float(), nullable=True),
        )

    bind = op.get_bind()
    insp = sa.inspect(bind)
    for table, column in FK_INDEXES:
        if not insp.has_table(table) or not _has_column(table, column):
            continue
        name = f"ix_{table}_{column}"
        existing = {i["name"] for i in insp.get_indexes(table)}
        if name not in existing:
            op.create_index(name, table, [column])


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    for table, column in FK_INDEXES:
        name = f"ix_{table}_{column}"
        if insp.has_table(table) and name in {i["name"] for i in insp.get_indexes(table)}:
            op.drop_index(name, table_name=table)
    for table in ("gps_devices", "app_settings", "push_subscriptions"):
        if _has_table(table):
            op.drop_table(table)
    if _has_column("auth_accounts", "email"):
        op.drop_index("ix_auth_accounts_email", table_name="auth_accounts")
        op.drop_column("auth_accounts", "email")
