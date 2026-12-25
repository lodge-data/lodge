"""Cut entities write amplification: drop dead indexes, tune autovacuum.

The facets scope scan read about ten dead index entries per live row,
because (a) `entities` carries 21 indexes and almost no update is HOT
(every update writes 21 index entries), (b) ingestion
holds multi-minute transactions that pin the vacuum horizon while
mention_count churns, and (c) two of those indexes have ZERO lifetime scans
(the planner provably never picks them):

- ix_entities_project_tenant_source_identity: strictly shadowed by
  ix_entities_project_tenant_source_scope, whose INCLUDE carries
  source_identity_key.
- ix_entities_active_non_document_authority: always loses to
  ix_entities_project_tenant_active_type plus a row filter.

Dropping them removes pure write amplification from the hottest write path in
the product ("Saving entities").

The autovacuum settings make reclaim keep pace with churn once ingestion
transactions commit: default thresholds on a large table wait for
tens of thousands of dead tuples; entity reads are index-only scans whose cost is set by
visibility-map freshness, so vacuum must run in minutes, not days. The
insert scale factor matters as much as the dead-tuple one — freshly
COPY-loaded pages are not all-visible until vacuumed, and materialization
loads tens of thousands of rows at once. Same treatment for
ontology_property_values (bulk-rebuilt by every materialization), whose facets aggregates are
the other measured victim.
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0467"
down_revision: Union[str, None] = "0466"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_AUTOVACUUM = (
    "autovacuum_vacuum_scale_factor = 0.02, "
    "autovacuum_vacuum_insert_scale_factor = 0.05, "
    "autovacuum_analyze_scale_factor = 0.02"
)


def upgrade() -> None:
    # DROP INDEX CONCURRENTLY cannot run inside a transaction block;
    # autocommit_block is the house mechanism (0035, 0171, 0447, 0465).
    with op.get_context().autocommit_block():
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS ix_entities_project_tenant_source_identity")
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS ix_entities_active_non_document_authority")
    # SHARE UPDATE EXCLUSIVE only: does not block reads or writes.
    op.execute(f"ALTER TABLE entities SET ({_AUTOVACUUM})")
    op.execute(f"ALTER TABLE ontology_property_values SET ({_AUTOVACUUM})")


def downgrade() -> None:
    op.execute(
        "ALTER TABLE entities RESET ("
        "autovacuum_vacuum_scale_factor, "
        "autovacuum_vacuum_insert_scale_factor, "
        "autovacuum_analyze_scale_factor)"
    )
    op.execute(
        "ALTER TABLE ontology_property_values RESET ("
        "autovacuum_vacuum_scale_factor, "
        "autovacuum_vacuum_insert_scale_factor, "
        "autovacuum_analyze_scale_factor)"
    )
    with op.get_context().autocommit_block():
        op.execute(
            "CREATE INDEX CONCURRENTLY IF NOT EXISTS "
            "ix_entities_project_tenant_source_identity "
            "ON entities (project_id, tenant_id, entity_type, source_asset_id, "
            "source_mapping_id, source_identity_key) "
            "WHERE archived_at IS NULL AND source_identity_key IS NOT NULL"
        )
        op.execute(
            "CREATE INDEX CONCURRENTLY IF NOT EXISTS "
            "ix_entities_active_non_document_authority "
            "ON entities (project_id, tenant_id, entity_type, id) "
            "WHERE archived_at IS NULL AND source_asset_kind IS DISTINCT FROM 'document'"
        )
