"""Branch twins of the two Main-only entity indexes.

``ix_entities_main_active_name`` and ``ix_entities_main_active_workspace_updated``
cover only ``project_branch_id IS NULL``. When a merged branch's entities count
as Main, a Main read also needs that branch's rows, and a partial index cannot
answer the ``IS NULL OR = ANY(members)`` predicate alone. These twins cover the
labelled rows, so each arm of the read has an index.

Both are built CONCURRENTLY: writes to ``entities`` continue during the build.

Revision ID: 0598
Revises: 0597
"""

import sqlalchemy as sa
from alembic import op

from backend.migrations.concurrent_indexes import (
    drop_index_concurrently,
    ensure_index_concurrently,
)

revision = "0598"
down_revision = "0597"
branch_labels = None
depends_on = None

_WHERE = "archived_at IS NULL AND project_branch_id IS NOT NULL"
_WHERE_FRAGMENT = "where ((archived_at is null) and (project_branch_id is not null))"
_NAME = "ix_entities_branch_active_name"
_UPDATED = "ix_entities_branch_active_workspace_updated"


def upgrade() -> None:
    ensure_index_concurrently(
        op,
        index_name=_NAME,
        table_name="entities",
        columns=["project_id", "canonical_name", "project_branch_id"],
        where=sa.text(_WHERE),
        expected_fragments=(
            "using btree (project_id, canonical_name, project_branch_id)",
            _WHERE_FRAGMENT,
        ),
    )
    ensure_index_concurrently(
        op,
        index_name=_UPDATED,
        table_name="entities",
        columns=["project_id", "project_branch_id", sa.text("updated_at DESC"), "id"],
        where=sa.text(_WHERE),
        expected_fragments=(
            "using btree (project_id, project_branch_id, updated_at desc, id)",
            _WHERE_FRAGMENT,
        ),
    )


def downgrade() -> None:
    drop_index_concurrently(op, _UPDATED)
    drop_index_concurrently(op, _NAME)
