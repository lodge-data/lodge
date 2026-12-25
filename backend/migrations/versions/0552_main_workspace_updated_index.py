"""Keep Main workspace pages independent of branch rebuilds.

Revision ID: 0552
Revises: 0551
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0552"
down_revision = "0551"
branch_labels = None
depends_on = None

_INDEX_NAME = "ix_entities_main_active_workspace_updated"


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.create_index(
            _INDEX_NAME,
            "entities",
            ["project_id", sa.text("updated_at DESC"), "id"],
            postgresql_where=sa.text("archived_at IS NULL AND project_branch_id IS NULL"),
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
