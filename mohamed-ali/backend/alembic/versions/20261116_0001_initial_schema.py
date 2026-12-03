"""Initialize the migration history.

Revision ID: 20261116_0001
Revises:
Create Date: 2026-11-16
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op

# Import the API registry so every shared feature model is attached to Base.metadata.
import app.api.v1.router  # noqa: F401
from app.db.base import Base

revision: str = "20261116_0001"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # This is the initial schema snapshot for a fresh project database.
    Base.metadata.create_all(bind=op.get_bind(), checkfirst=True)


def downgrade() -> None:
    # Only use downgrade on a fresh database created by this initial revision.
    Base.metadata.drop_all(bind=op.get_bind(), checkfirst=True)
