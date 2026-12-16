"""Add review and integration feature tables and optional driver/event fields.

Revision ID: 20261211_0002
Revises: 20261116_0001
"""
from __future__ import annotations
from typing import Sequence, Union
from alembic import op
import app.api.v1.router  # noqa: F401 - register all shared models
from app.db.base import Base

revision: str = "20261211_0002"
down_revision: Union[str, None] = "20261116_0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    op.execute("""DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM pg_enum e JOIN pg_type t ON t.oid=e.enumtypid
                   WHERE t.typname='request_status' AND e.enumlabel='guardian_awaiting')
           AND NOT EXISTS (SELECT 1 FROM pg_enum e JOIN pg_type t ON t.oid=e.enumtypid
                           WHERE t.typname='request_status' AND e.enumlabel='awaiting_guardian') THEN
            ALTER TYPE request_status RENAME VALUE 'guardian_awaiting' TO 'awaiting_guardian';
        END IF;
    END $$""")
    # Safe for both databases created from the first revision and existing installs.
    feature_tables = [Base.metadata.tables[name] for name in (
        "announcements", "notifications", "discipline_records",
        "event_registration_windows", "event_student_registrations", "complaint_forwards",
    )]
    Base.metadata.create_all(bind=bind, tables=feature_tables, checkfirst=True)
    for table, column, definition in (
        ("drivers", "name_ar", "VARCHAR(60)"),
        ("drivers", "name_en", "VARCHAR(60)"),
        ("drivers", "company_account_id", "UUID"),
        ("drivers", "license_expires_on", "DATE"),
        ("drivers", "updated_by_company_at", "TIMESTAMPTZ"),
        ("bus_event_requests", "cancellation_reason", "VARCHAR(500)"),
        ("bus_event_requests", "cancelled_by", "UUID"),
        ("bus_event_requests", "cancelled_at", "TIMESTAMPTZ"),
        ("event_registration_windows", "places", "INTEGER NOT NULL DEFAULT 1"),
        ("trips", "started_by_user_id", "UUID"),
        ("trips", "ended_by_user_id", "UUID"),
        ("requests", "action_taken", "BOOLEAN NOT NULL DEFAULT FALSE"),
        ("requests", "permit_details", "JSONB NOT NULL DEFAULT '{}'::jsonb"),
    ):
        op.execute(f'ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {column} {definition}')
    op.execute("UPDATE drivers SET license_expires_on = DATE '2000-01-01' WHERE license_expires_on IS NULL")
    op.execute("ALTER TABLE drivers ALTER COLUMN license_expires_on SET NOT NULL")
    op.execute("""DO $$ BEGIN
        IF NOT EXISTS (
            SELECT 1 FROM pg_constraint c
            WHERE c.conrelid = 'drivers'::regclass AND c.contype = 'f'
              AND pg_get_constraintdef(c.oid) LIKE '%company_account_id%'
        ) THEN
            ALTER TABLE drivers ADD CONSTRAINT fk_drivers_company_account
            FOREIGN KEY (company_account_id) REFERENCES auth_accounts(id) ON DELETE SET NULL;
        END IF;
    END $$""")


def downgrade() -> None:
    # Keep the shared feature tables: the initial schema snapshot includes them for new installs.
    for table, column in (
        ("drivers", "name_ar"), ("drivers", "name_en"),
        ("drivers", "company_account_id"),
        ("drivers", "license_expires_on"), ("drivers", "updated_by_company_at"),
        ("bus_event_requests", "cancellation_reason"), ("bus_event_requests", "cancelled_by"),
        ("bus_event_requests", "cancelled_at"),
        ("event_registration_windows", "places"),
        ("trips", "started_by_user_id"), ("trips", "ended_by_user_id"),
        ("requests", "action_taken"),
        ("requests", "permit_details"),
    ):
        op.execute(f'ALTER TABLE {table} DROP COLUMN IF EXISTS {column}')
