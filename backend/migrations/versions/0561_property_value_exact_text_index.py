"""Cover ordinary exact-text filters without random heap reads.

Revision ID: 0561
Revises: 0560
"""

from alembic import op

revision = "0561"
down_revision = "0560"
branch_labels = None
depends_on = None

_SHORT_INDEX = "ix_ontology_prop_values_text_exact_short"
_RELATIONSHIP_SHORT_INDEX = "ix_ontology_prop_values_relationship_text_exact_short"


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute(
            f"""
            CREATE INDEX CONCURRENTLY IF NOT EXISTS {_SHORT_INDEX}
            ON ontology_property_values (
                project_id, tenant_id, property_name, value_text,
                entity_id, project_branch_id
            )
            WHERE value_text IS NOT NULL
              AND entity_id IS NOT NULL
              AND octet_length(value_text) <= 512
            """
        )
        op.execute(
            f"""
            CREATE INDEX CONCURRENTLY IF NOT EXISTS {_RELATIONSHIP_SHORT_INDEX}
            ON ontology_property_values (
                project_id, tenant_id, property_name, value_text,
                relationship_id, project_branch_id
            )
            WHERE value_text IS NOT NULL
              AND relationship_id IS NOT NULL
              AND octet_length(value_text) <= 512
            """
        )
    op.execute(
        "ALTER TABLE ontology_property_values SET ("
        "autovacuum_analyze_scale_factor = 0.001, "
        "autovacuum_analyze_threshold = 1000)"
    )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {_RELATIONSHIP_SHORT_INDEX}")
        op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {_SHORT_INDEX}")
    op.execute("ALTER TABLE ontology_property_values SET (autovacuum_analyze_scale_factor = 0.02)")
