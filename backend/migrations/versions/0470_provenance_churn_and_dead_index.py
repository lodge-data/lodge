"""Provenance/typed-value churn autovacuum; drop a zero-scan provenance index.

A property-provenance materialization stage writes one row per entity per
property, millions of rows for a large run, through twelve-plus indexes.
``ix_ontology_property_prov_relationship_property`` has ZERO lifetime scans
(the plain ``relationship_id`` index answers everything it was
shaped for), so it is pure write amplification on the heaviest insert path
in materialization. ``ix_ontology_property_provenance_document_chunk_id``
also shows zero scans but STAYS: it supports FK-side deletes when document
chunks are removed, and dropping it would turn every chunk delete into a
sequential scan of a multi-million-row table.

Autovacuum: the same 0467/0468 knobs for the two bulk-churned sidecars.
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0470"
down_revision: Union[str, None] = "0469"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_AUTOVACUUM = (
    "autovacuum_vacuum_scale_factor = 0.02, "
    "autovacuum_vacuum_insert_scale_factor = 0.05, "
    "autovacuum_analyze_scale_factor = 0.02"
)
_TABLES = ("ontology_property_provenance", "ontology_property_values")


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute(
            "DROP INDEX CONCURRENTLY IF EXISTS ix_ontology_property_prov_relationship_property"
        )
    for table in _TABLES:
        op.execute(f"ALTER TABLE {table} SET ({_AUTOVACUUM})")


def downgrade() -> None:
    for table in _TABLES:
        op.execute(
            f"ALTER TABLE {table} RESET ("
            "autovacuum_vacuum_scale_factor, "
            "autovacuum_vacuum_insert_scale_factor, "
            "autovacuum_analyze_scale_factor)"
        )
    with op.get_context().autocommit_block():
        op.execute(
            "CREATE INDEX CONCURRENTLY IF NOT EXISTS "
            "ix_ontology_property_prov_relationship_property "
            "ON ontology_property_provenance (tenant_id, relationship_id, property_name)"
        )
