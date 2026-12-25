"""Find another project's links into a record by the record.

A record's relationship reads include the edges other projects store into
it. Those edges carry the record's project in their endpoint stamp, so a
partial index on (stamp, endpoint) answers "the links into these records"
with a point lookup instead of every edge of a hub record. The existing
``(stamp, project_id)`` indexes cannot: they lack the endpoint.

Revision ID: 0848_inbound_link_indexes
Revises: 0847_bundle_relationship_probe
"""

from alembic import op
from sqlalchemy import text

from backend.migrations.concurrent_indexes import (
    LONG_BUILD_LOCK_TIMEOUT_MS,
    LONG_BUILD_STATEMENT_TIMEOUT_MS,
    drop_index_concurrently,
    ensure_index_concurrently,
)

revision = "0848_inbound_link_indexes"
down_revision = "0847_bundle_relationship_probe"
branch_labels = None
depends_on = None

_INDEXES = {
    "ix_entity_relationships_inbound_to": ("to_entity_project_id", "to_entity_id"),
    "ix_entity_relationships_inbound_from": ("from_entity_project_id", "from_entity_id"),
}


def upgrade() -> None:
    for name, (stamp, endpoint) in _INDEXES.items():
        ensure_index_concurrently(
            op,
            index_name=name,
            table_name="entity_relationships",
            columns=[stamp, endpoint],
            where=text(f"{stamp} IS NOT NULL"),
            expected_fragments=("using btree", f"({stamp}, {endpoint})", "is not null"),
            unexpected_fragments=("unique index",),
            build_lock_timeout_ms=LONG_BUILD_LOCK_TIMEOUT_MS,
            build_statement_timeout_ms=LONG_BUILD_STATEMENT_TIMEOUT_MS,
        )


def downgrade() -> None:
    for name in _INDEXES:
        drop_index_concurrently(op, name)
