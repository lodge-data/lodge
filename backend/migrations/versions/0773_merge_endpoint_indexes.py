"""Index the entity ids an entity merge looks up.

Accepting a duplicate re-points the retired entity's relationship
contributions by ``from_entity_id``/``to_entity_id`` and its graph-revision
memberships by ``member_entity_id``. None of those columns led an index, so
each merge scanned the 18 GB contributions table (39s of a 48s review merge in
production) and the whole membership unique index.
"""

from alembic import op

from backend.migrations.concurrent_indexes import (
    LONG_BUILD_LOCK_TIMEOUT_MS,
    LONG_BUILD_STATEMENT_TIMEOUT_MS,
    drop_index_concurrently,
    ensure_index_concurrently,
)

revision = "0773"
down_revision = "0772"
branch_labels = None
depends_on = None

_INDEXES = (
    (
        "ix_ontology_relationship_contrib_from_entity",
        "ontology_relationship_contributions",
        "from_entity_id",
    ),
    (
        "ix_ontology_relationship_contrib_to_entity",
        "ontology_relationship_contributions",
        "to_entity_id",
    ),
    (
        "ix_entity_graph_revision_memberships_member_entity",
        "entity_graph_revision_memberships",
        "member_entity_id",
    ),
)


def upgrade() -> None:
    for name, table, column in _INDEXES:
        ensure_index_concurrently(
            op,
            index_name=name,
            table_name=table,
            columns=[column],
            expected_fragments=(f"({column})",),
            build_lock_timeout_ms=LONG_BUILD_LOCK_TIMEOUT_MS,
            build_statement_timeout_ms=LONG_BUILD_STATEMENT_TIMEOUT_MS,
        )


def downgrade() -> None:
    for name, _table, _column in reversed(_INDEXES):
        drop_index_concurrently(op, name, attempts=6)
