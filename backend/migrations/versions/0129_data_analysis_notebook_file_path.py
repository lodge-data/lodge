"""Add persisted notebook file path.

Revision ID: 0129
Revises: 0128
"""

from __future__ import annotations

from alembic import op

revision = "0129"
down_revision = "0128"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE data_analysis_notebooks
        ADD COLUMN IF NOT EXISTS file_path VARCHAR(1024) NOT NULL DEFAULT ''
        """
    )


def downgrade() -> None:
    op.execute(
        """
        ALTER TABLE data_analysis_notebooks
        DROP COLUMN IF EXISTS file_path
        """
    )
