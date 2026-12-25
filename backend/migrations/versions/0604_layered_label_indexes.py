"""Label indexes for layered tables that lacked one.

Compaction's second pass and completion checks find a layered member's rows by
``project_branch_id``. These two tables had no index leading with it, so each
check scanned them in full. Partial on
branch-labelled rows, so Main rows never enter them.

Revision ID: 0604
Revises: 0603
"""

import sqlalchemy as sa
from alembic import op

from backend.migrations.concurrent_indexes import drop_index_concurrently, ensure_index_concurrently

revision = "0604"
down_revision = "0603"
branch_labels = None
depends_on = None

_INDEXES = (
    ("ix_entity_ts_source_refs_branch_label", "entity_timeseries_source_refs"),
    ("ix_tabular_relationship_bundles_branch_label", "tabular_relationship_bundles"),
)


def upgrade():
    for index_name, table_name in _INDEXES:
        ensure_index_concurrently(
            op,
            index_name=index_name,
            table_name=table_name,
            columns=["project_branch_id"],
            where=sa.text("project_branch_id IS NOT NULL"),
            expected_fragments=("(project_branch_id)", "project_branch_id is not null"),
        )


def downgrade():
    for index_name, _table in _INDEXES:
        drop_index_concurrently(op, index_name)
