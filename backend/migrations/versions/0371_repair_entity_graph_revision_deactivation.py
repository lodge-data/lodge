"""Repair a missing entity graph revision lifecycle column.

Revision ID: 0371
Revises: 0370
"""

from __future__ import annotations

from alembic import op

revision = "0371"
down_revision = "0370"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE entity_graph_revisions
        ADD COLUMN IF NOT EXISTS deactivated_at TIMESTAMPTZ
        """
    )


def downgrade() -> None:
    # Migration 0298 owns this column. This repair migration only converges
    # databases where that historical DDL was absent despite a newer stamp.
    pass
