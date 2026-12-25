"""Index the access tables' cascading foreign keys into branch-scoped parents.

A branch purge deletes branch rows of ``data_tables``, ``entity_relationships``
and ``network_graph_projections`` in bulk. Postgres follows each ON DELETE
CASCADE by searching the child table for the deleted parent id, so a child
column that leads no index is scanned once per deleted parent row.
"""

from alembic import op

from backend.migrations.concurrent_indexes import (
    LONG_BUILD_LOCK_TIMEOUT_MS,
    drop_index_concurrently,
    ensure_index_concurrently,
)

revision = "0748"
down_revision = "0709"
branch_labels = None
depends_on = None

# (schema, table, column, index). Each index leads with the referencing column.
_INDEXES = (
    (
        "public",
        "access_column_requirements",
        "datatable_id",
        "ix_access_column_requirements_datatable",
    ),
    (
        "public",
        "entity_restricted_properties",
        "relationship_id",
        "ix_entity_restricted_properties_relationship",
    ),
    (
        "lodge_private",
        "network_analysis_receipts",
        "projection_id",
        "ix_network_analysis_receipts_projection",
    ),
    ("lodge_private", "table_row_reviews", "table_id", "ix_table_row_reviews_table"),
    ("lodge_private", "table_row_rule_targets", "table_id", "ix_table_row_rule_targets_table"),
)


def upgrade() -> None:
    for schema, table, column, index in _INDEXES:
        ensure_index_concurrently(
            op,
            index_name=index,
            table_name=table,
            schema=schema,
            columns=[column],
            build_lock_timeout_ms=LONG_BUILD_LOCK_TIMEOUT_MS,
            expected_fragments=(f"using btree ({column})",),
        )


def downgrade() -> None:
    for schema, _table, _column, index in reversed(_INDEXES):
        drop_index_concurrently(op, index, schema=schema)
