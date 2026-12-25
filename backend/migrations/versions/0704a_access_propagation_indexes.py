"""Index the child columns that record-access propagation updates by.

When a record's access changes, ``lodge_propagate_record_access`` updates each
dependent table ``WHERE <parent column> = <record id>``. Two of those columns led
no index, so every propagated entity scanned all projection nodes and every
propagated relationship scanned all projection edges. On a large graph
that makes the 0705 conversion take seconds per converted record. These indexes
run before 0705 so the conversion and every later access change look up the
dependents directly. The edge index is the one 0721 also ensures, under the
same name, so 0721 finds it already built.
"""

from alembic import op

from backend.migrations.concurrent_indexes import (
    LONG_BUILD_LOCK_TIMEOUT_MS,
    drop_index_concurrently,
    ensure_index_concurrently,
)

revision = "0704a"
down_revision = "0704"
branch_labels = None
depends_on = None

# (table, column, index). Each index leads with the propagation lookup column.
_INDEXES = (
    (
        "network_graph_projection_edges",
        "relationship_id",
        "ix_network_graph_projection_edges_relationship",
    ),
    (
        "network_graph_projection_nodes",
        "entity_id",
        "ix_network_graph_projection_nodes_entity",
    ),
)


def upgrade() -> None:
    for table, column, index in _INDEXES:
        ensure_index_concurrently(
            op,
            index_name=index,
            table_name=table,
            schema="public",
            columns=[column],
            build_lock_timeout_ms=LONG_BUILD_LOCK_TIMEOUT_MS,
            expected_fragments=(f"using btree ({column})",),
        )


def downgrade() -> None:
    for _table, _column, index in reversed(_INDEXES):
        drop_index_concurrently(op, index, schema="public")
