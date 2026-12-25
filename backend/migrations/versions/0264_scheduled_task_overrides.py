"""Add scheduled task runtime overrides.

Revision ID: 0264
Revises: 0263
Create Date: 2026-06-05
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "0264"
down_revision = "0263"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "scheduled_task_state",
        sa.Column("cron_override", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "scheduled_task_state",
        sa.Column("enabled_override", sa.Boolean(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("scheduled_task_state", "enabled_override")
    op.drop_column("scheduled_task_state", "cron_override")
