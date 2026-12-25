"""Add the entity workspace updated-order index.

Revision ID: 0489
Revises: 0488
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0489"
down_revision = "0488"
branch_labels = None
depends_on = None

_INDEX_NAME = "ix_entities_project_active_workspace_updated"
_ACTIVE_ROWS = sa.text("archived_at IS NULL")


def upgrade() -> None:
    # entities is a high-write, million-row production table. Build outside a
    # transaction so reads and materialization writes remain available.
    with op.get_context().autocommit_block():
        op.create_index(
            _INDEX_NAME,
            "entities",
            ["project_id", sa.text("updated_at DESC"), "id"],
            postgresql_where=_ACTIVE_ROWS,
            postgresql_concurrently=True,
            if_not_exists=True,
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.drop_index(
            _INDEX_NAME,
            table_name="entities",
            postgresql_concurrently=True,
            if_exists=True,
        )
