"""Drop three zero-value indexes on the materialization write path.

Prod scan counts plus a full read-path audit (every predicate in the
codebase checked against each index's columns):

- ``ix_ontology_property_prov_entity_property`` (tenant_id, entity_id,
  property_name), 474MB, ZERO scans. No reader anywhere puts ``tenant_id``
  first in a provenance predicate, so the leading column makes the index
  unusable; every entity-keyed read is served by
  ``ix_ontology_property_prov_entity``. Same shape as the
  ``relationship_property`` drop in 0470, mirrored on the entity side.
- ``ix_ontology_property_prov_value`` (value_fingerprint), 199MB, ZERO
  scans. ``value_fingerprint`` is never a predicate — it is only projected
  and aggregated in Python (claims, fingerprints) — and this table has no
  ON CONFLICT arbiter.
- ``ix_entity_tabular_contrib_project_tenant`` (project_id, tenant_id),
  29MB. Exact-key duplicate of
  ``ix_entity_tabular_contrib_project_tenant_audit_cover`` (same keys plus
  INCLUDE payload); everything it answers, the cover answers.

Deliberately NOT dropped, despite zero/low scans: the FK-side indexes
(document_chunk_id, document, document_contribution, and the
prod-only source_transaction_id index) — RI triggers need them or every
parent delete seq-scans a multi-million-row table; and the boolean/date/
number typed-value indexes — live user-facing filter/facet readers that are
merely cold, and partial, so near-free to keep.

The win is write amplification on the two heaviest insert tables of a
materialization run — on the Azure VM every avoidable index byte competes
for the cached-disk bandwidth cap that froze the box on Aug 24 — plus
~673MB of storage and vacuum work.
"""

from typing import Sequence, Union

from alembic import op

from backend.migrations.concurrent_indexes import drop_index_concurrently

revision: str = "0498"
down_revision: Union[str, None] = "0497"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_DROPPED = (
    "ix_ontology_property_prov_entity_property",
    "ix_ontology_property_prov_value",
    "ix_entity_tabular_contrib_project_tenant",
)


def upgrade() -> None:
    for index_name in _DROPPED:
        drop_index_concurrently(op, index_name)


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute(
            "CREATE INDEX CONCURRENTLY IF NOT EXISTS "
            "ix_ontology_property_prov_entity_property "
            "ON ontology_property_provenance (tenant_id, entity_id, property_name)"
        )
        op.execute(
            "CREATE INDEX CONCURRENTLY IF NOT EXISTS "
            "ix_ontology_property_prov_value "
            "ON ontology_property_provenance (value_fingerprint)"
        )
        op.execute(
            "CREATE INDEX CONCURRENTLY IF NOT EXISTS "
            "ix_entity_tabular_contrib_project_tenant "
            "ON entity_tabular_contributions (project_id, tenant_id)"
        )
