"""Add scheduled task cancellation marker.

Revision ID: 0263
Revises: 0262
Create Date: 2026-06-05
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "0263"
down_revision = "0262"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "scheduled_task_state",
        sa.Column("cancel_requested_at", sa.DateTime(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("scheduled_task_state", "cancel_requested_at")
