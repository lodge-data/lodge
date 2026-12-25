"""Record the Main contract version a resolution-contract lineage descends from.

Revision ID: 0444
Revises: 0443
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0444"
down_revision = "0443"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "entity_resolution_contracts",
        sa.Column("main_base_version", sa.Integer(), nullable=True),
    )
    # Backfill the ancestor every existing row would have been stamped with:
    # the highest Main-scope version for the same type that predates the row.
    # Without it every contract authored before this migration looks like a
    # lineage with no Main ancestor, and branch merge would refuse to promote
    # policy onto a type that already has a Main contract.
    op.execute(
        """
        UPDATE entity_resolution_contracts AS current
        SET main_base_version = (
            SELECT MAX(base.version)
            FROM entity_resolution_contracts AS base
            WHERE base.project_branch_id IS NULL
              AND base.project_id IS NOT DISTINCT FROM current.project_id
              AND base.tenant_id IS NOT DISTINCT FROM current.tenant_id
              AND base.entity_type_name = current.entity_type_name
              AND base.version < current.version
        )
        """
    )


def downgrade() -> None:
    op.drop_column("entity_resolution_contracts", "main_base_version")
