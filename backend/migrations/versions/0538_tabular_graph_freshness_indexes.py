"""Index scoped graph freshness without expanding relationship observations.

Revision ID: 0538
Revises: 0537
"""

from alembic import op

from backend.migrations.concurrent_indexes import (
    drop_index_concurrently,
    ensure_index_concurrently,
)

revision = "0538"
down_revision = "0537"
branch_labels = None
depends_on = None

_INDEXES = (
    ("ix_tabular_bundle_graph_freshness", "tabular_relationship_bundles"),
    ("ix_tabular_mapping_graph_freshness", "tabular_ontology_mappings"),
)
_COLUMNS = ["project_id", "tenant_id", "updated_at", "project_branch_id"]


def upgrade() -> None:
    for name, table in _INDEXES:
        ensure_index_concurrently(
            op,
            index_name=name,
            table_name=table,
            columns=_COLUMNS,
            expected_fragments=(
                f".{table} using btree ",
                "(project_id, tenant_id, updated_at, project_branch_id)",
            ),
            unexpected_fragments=("unique index", " where "),
        )


def downgrade() -> None:
    for name, _table in reversed(_INDEXES):
        drop_index_concurrently(op, name)
