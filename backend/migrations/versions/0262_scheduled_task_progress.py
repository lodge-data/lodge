"""Add progress fields to scheduled task state.

Revision ID: 0262
Revises: 0261
Create Date: 2026-06-05
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0262"
down_revision = "0261"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "scheduled_task_state",
        sa.Column("progress_phase", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "scheduled_task_state",
        sa.Column("progress_message", sa.Text(), nullable=True),
    )
    op.add_column(
        "scheduled_task_state",
        sa.Column("progress_current", sa.BigInteger(), nullable=True),
    )
    op.add_column(
        "scheduled_task_state",
        sa.Column("progress_total", sa.BigInteger(), nullable=True),
    )
    op.add_column(
        "scheduled_task_state",
        sa.Column("progress_updated_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("scheduled_task_state", "progress_updated_at")
    op.drop_column("scheduled_task_state", "progress_total")
    op.drop_column("scheduled_task_state", "progress_current")
    op.drop_column("scheduled_task_state", "progress_message")
    op.drop_column("scheduled_task_state", "progress_phase")
