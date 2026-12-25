"""add scheduled_task_state table

Revision ID: 0019
Revises: 0018
Create Date: 2026-04-08 19:00:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0019"
down_revision: Union[str, None] = "0018"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "scheduled_task_state",
        sa.Column("task_name", sa.String(128), nullable=False),
        sa.Column("last_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_status", sa.String(16), nullable=True),
        sa.Column("last_error", sa.String(2048), nullable=True),
        sa.Column("last_duration_ms", sa.Integer(), nullable=True),
        sa.Column("next_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("task_name"),
    )
    op.create_index(
        "ix_scheduled_task_state_next_run_at",
        "scheduled_task_state",
        ["next_run_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_scheduled_task_state_next_run_at", table_name="scheduled_task_state")
    op.drop_table("scheduled_task_state")
