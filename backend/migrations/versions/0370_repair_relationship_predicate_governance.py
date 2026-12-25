"""Repair missing relationship predicate-governance columns.

Revision ID: 0370
Revises: 0369
"""

from __future__ import annotations

from alembic import op

revision = "0370"
down_revision = "0369"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE relationship_type_definitions
        ADD COLUMN IF NOT EXISTS predicate_aliases JSONB NOT NULL DEFAULT '[]',
        ADD COLUMN IF NOT EXISTS qualifier_discriminators JSONB NOT NULL DEFAULT '[]'
        """
    )


def downgrade() -> None:
    # Migration 0300 owns these columns. This repair migration only converges
    # databases where that historical DDL was absent despite a newer stamp.
    pass
