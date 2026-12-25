"""allow cancelled status for disaster-recovery drills

Revision ID: 0259
Revises: 0258
Create Date: 2026-06-05 17:25:00.000000
"""

from __future__ import annotations

from alembic import op

revision = "0259"
down_revision = "0258"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint(
        "pitr_restore_drills_status_check",
        "pitr_restore_drills",
        type_="check",
    )
    op.create_check_constraint(
        "pitr_restore_drills_status_check",
        "pitr_restore_drills",
        "status IN ('queued', 'running', 'success', 'failure', 'cancelled')",
    )


def downgrade() -> None:
    op.drop_constraint(
        "pitr_restore_drills_status_check",
        "pitr_restore_drills",
        type_="check",
    )
    op.create_check_constraint(
        "pitr_restore_drills_status_check",
        "pitr_restore_drills",
        "status IN ('queued', 'running', 'success', 'failure')",
    )
