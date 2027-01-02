"""Bookings decide buses: line seats and times set by the office, many buses per line with a stop
split and several supervisors, a term fee and bus reveal date, and the Abu El Hol fleet request.

Revision ID: 20270102_0005
Revises: 20270102_0004
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20270102_0005"
down_revision = "20270102_0004"
branch_labels = None
depends_on = None

JSONB = postgresql.JSONB(astext_type=sa.Text())

NEW_COLUMNS = {
    "lines": [
        sa.Column("morning_departure_time", sa.Time(), nullable=True),
        sa.Column("bus_plan", JSONB, nullable=True),
    ],
    "drivers": [
        sa.Column("national_id", sa.String(length=20), nullable=True),
        sa.Column("photo_key", sa.String(length=80), nullable=True),
        sa.Column("license_photo_key", sa.String(length=80), nullable=True),
    ],
    "buses": [
        sa.Column("license_photo_key", sa.String(length=80), nullable=True),
        sa.Column("photo_key", sa.String(length=80), nullable=True),
        sa.Column("inspection_expires_on", sa.Date(), nullable=True),
    ],
    "line_assignments": [
        sa.Column("supervisor_user_ids", JSONB, nullable=False, server_default="[]"),
        sa.Column("stop_ids", JSONB, nullable=True),
    ],
    "trips": [
        sa.Column("supervisor_user_ids", JSONB, nullable=False, server_default="[]"),
    ],
    "terms": [
        sa.Column("fee_piasters", sa.BigInteger(), nullable=True),
        sa.Column("bus_details_from", sa.Date(), nullable=True),
    ],
    "subscriptions": [
        sa.Column("bus_assignment_id", postgresql.UUID(as_uuid=True), nullable=True),
    ],
}


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    # A fresh database already has all of this: the initial migration creates every model's table.
    for table, columns in NEW_COLUMNS.items():
        have = {c["name"] for c in inspector.get_columns(table)}
        for column in columns:
            if column.name not in have:
                op.add_column(table, column)
    # The one supervisor a bus had so far becomes the first of its list.
    op.execute(
        "UPDATE line_assignments SET supervisor_user_ids = jsonb_build_array(supervisor_user_id::text) "
        "WHERE supervisor_user_id IS NOT NULL AND supervisor_user_ids = '[]'::jsonb"
    )
    op.execute(
        "UPDATE trips SET supervisor_user_ids = jsonb_build_array(supervisor_user_id::text) "
        "WHERE supervisor_user_id IS NOT NULL AND supervisor_user_ids = '[]'::jsonb"
    )

    if not inspector.has_table("fleet_requests"):
        status = postgresql.ENUM("waiting_company", "waiting_office", "agreed", "cancelled", name="fleet_request_status")
        status.create(bind, checkfirst=True)
        op.create_table(
            "fleet_requests",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("reference", sa.String(length=30), nullable=False, unique=True),
            sa.Column("term_id", postgresql.UUID(as_uuid=True), nullable=True, index=True),
            sa.Column("items", JSONB, nullable=False),
            sa.Column("needed_by", sa.Date(), nullable=True),
            sa.Column("note", sa.Text(), nullable=True),
            sa.Column("status", postgresql.ENUM(name="fleet_request_status", create_type=False), nullable=False, index=True),
            sa.Column("history", JSONB, nullable=False),
            sa.Column("created_by", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        )
    if not inspector.has_table("fleet_units"):
        unit_status = postgresql.ENUM("submitted", "approved", "rejected", name="fleet_unit_status")
        unit_status.create(bind, checkfirst=True)
        op.create_table(
            "fleet_units",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("request_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("fleet_requests.id"), nullable=False, index=True),
            sa.Column("bus_type", postgresql.ENUM(name="bus_type", create_type=False), nullable=False),
            sa.Column("plate_number", sa.String(length=20), nullable=False),
            sa.Column("bus_license_photo_key", sa.String(length=80), nullable=True),
            sa.Column("bus_photo_key", sa.String(length=80), nullable=True),
            sa.Column("inspection_expires_on", sa.Date(), nullable=True),
            sa.Column("driver_name_ar", sa.String(length=60), nullable=False),
            sa.Column("driver_name_en", sa.String(length=60), nullable=True),
            sa.Column("driver_phone", sa.String(length=20), nullable=False),
            sa.Column("driver_national_id", sa.String(length=20), nullable=False),
            sa.Column("driver_license_number", sa.String(length=50), nullable=True),
            sa.Column("driver_license_expires_on", sa.Date(), nullable=True),
            sa.Column("driver_photo_key", sa.String(length=80), nullable=True),
            sa.Column("driver_license_photo_key", sa.String(length=80), nullable=True),
            sa.Column("status", postgresql.ENUM(name="fleet_unit_status", create_type=False), nullable=False, index=True),
            sa.Column("rejection_reason", sa.String(length=300), nullable=True),
            sa.Column("replaces_unit_id", postgresql.UUID(as_uuid=True), nullable=True),
            sa.Column("bus_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("buses.id"), nullable=True),
            sa.Column("driver_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("drivers.id"), nullable=True),
            sa.Column("reviewed_by", postgresql.UUID(as_uuid=True), nullable=True),
            sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        )


def downgrade() -> None:
    op.drop_table("fleet_units")
    op.drop_table("fleet_requests")
    op.execute("DROP TYPE IF EXISTS fleet_unit_status")
    op.execute("DROP TYPE IF EXISTS fleet_request_status")
    for table, columns in NEW_COLUMNS.items():
        for column in columns:
            op.drop_column(table, column.name)
