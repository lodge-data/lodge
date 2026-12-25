"""Add materialized_text_hash column to document_workspaces.

Revision ID: 0130
Revises: 0129
Create Date: 2026-04-29

Used by the workspace indexing worker as a skip-on-unchanged signal:
the worker hashes the live ``materialized_text`` and compares against
this column. When equal, the worker skips chunking and embedding work,
which keeps frequent document-workspace saves inexpensive.

Hash column is nullable so existing rows don't need a backfill: the
first reindex pass populates it. Idempotent ADD COLUMN IF NOT EXISTS
so the migration is safe to re-run.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0130"
down_revision = "0129"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE document_workspaces
        ADD COLUMN IF NOT EXISTS materialized_text_hash VARCHAR(64)
        """
    )


def downgrade() -> None:
    with op.batch_alter_table("document_workspaces") as batch_op:
        batch_op.drop_column("materialized_text_hash")
    # Keep ``sa`` referenced because this migration imports SQLAlchemy for
    # Alembic compatibility while the downgrade uses batch_alter_table only.
    _ = sa
