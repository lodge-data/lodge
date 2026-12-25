"""allow queued status for disaster-recovery drills

Revision ID: 0257
Revises: 0256
Create Date: 2026-06-05 15:40:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0257"
down_revision: Union[str, None] = "0256"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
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


def downgrade() -> None:
    op.drop_constraint(
        "pitr_restore_drills_status_check",
        "pitr_restore_drills",
        type_="check",
    )
    op.create_check_constraint(
        "pitr_restore_drills_status_check",
        "pitr_restore_drills",
        "status IN ('running', 'success', 'failure')",
    )
    op.drop_constraint(
        "object_storage_restore_drills_status_check",
        "object_storage_restore_drills",
        type_="check",
    )
    op.create_check_constraint(
        "object_storage_restore_drills_status_check",
        "object_storage_restore_drills",
        "status IN ('running', 'success', 'failure')",
    )
