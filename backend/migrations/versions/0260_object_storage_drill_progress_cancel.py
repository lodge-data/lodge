"""add object-storage drill progress and cancelled status

Revision ID: 0260
Revises: 0259
Create Date: 2026-06-05 17:35:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0260"
down_revision = "0259"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint(
        "object_storage_restore_drills_status_check",
        "object_storage_restore_drills",
        type_="check",
    )
    op.create_check_constraint(
        "object_storage_restore_drills_status_check",
        "object_storage_restore_drills",
        "status IN ('queued', 'running', 'success', 'failure', 'cancelled')",
    )
    op.add_column(
        "object_storage_restore_drills",
        sa.Column("progress_phase", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "object_storage_restore_drills",
        sa.Column("progress_message", sa.Text(), nullable=True),
    )
    op.add_column(
        "object_storage_restore_drills",
        sa.Column("progress_updated_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("object_storage_restore_drills", "progress_updated_at")
    op.drop_column("object_storage_restore_drills", "progress_message")
    op.drop_column("object_storage_restore_drills", "progress_phase")
    op.drop_constraint(
        "object_storage_restore_drills_status_check",
        "object_storage_restore_drills",
        type_="check",
    )
    op.create_check_constraint(
        "object_storage_restore_drills_status_check",
        "object_storage_restore_drills",
        "status IN ('queued', 'running', 'success', 'failure')",
    )
