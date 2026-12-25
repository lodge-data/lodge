"""add PITR drill progress checkpoints

Revision ID: 0258
Revises: 0257
Create Date: 2026-06-05 16:05:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0258"
down_revision = "0257"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "pitr_restore_drills",
        sa.Column("progress_phase", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "pitr_restore_drills",
        sa.Column("progress_message", sa.Text(), nullable=True),
    )
    op.add_column(
        "pitr_restore_drills",
        sa.Column("progress_updated_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("pitr_restore_drills", "progress_updated_at")
    op.drop_column("pitr_restore_drills", "progress_message")
    op.drop_column("pitr_restore_drills", "progress_phase")
