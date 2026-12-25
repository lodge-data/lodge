"""Add indexes for network projection freshness signatures.

Revision ID: 0272
Revises: 0271
Create Date: 2026-06-06

Project-scale network projection reads recompute freshness signatures
from counts plus ``max(updated_at)`` tokens. These indexes keep those
checks on project-scoped btree ranges and are built concurrently because
the underlying tables are hot during ontology projection runs.
"""

from __future__ import annotations

from alembic import op

# revision identifiers, used by Alembic.
revision = "0272"
down_revision = "0271"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.create_index(
            "ix_entities_project_tenant_active_updated",
            "entities",
            ["project_id", "tenant_id", "archived_at", "updated_at"],
            postgresql_concurrently=True,
            if_not_exists=True,
        )
        op.create_index(
            "ix_entity_relationships_project_tenant_updated",
            "entity_relationships",
            ["project_id", "tenant_id", "updated_at"],
            postgresql_concurrently=True,
            if_not_exists=True,
        )
        op.create_index(
            "ix_ontology_relationship_contrib_project_updated",
            "ontology_relationship_contributions",
            ["project_id", "updated_at"],
            postgresql_concurrently=True,
            if_not_exists=True,
        )
        op.create_index(
            "ix_entity_identifier_claims_project_revoked_updated",
            "entity_identifier_claims",
            ["project_id", "revoked_at", "updated_at"],
            postgresql_concurrently=True,
            if_not_exists=True,
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.drop_index(
            "ix_entity_identifier_claims_project_revoked_updated",
            table_name="entity_identifier_claims",
            postgresql_concurrently=True,
            if_exists=True,
        )
        op.drop_index(
            "ix_ontology_relationship_contrib_project_updated",
            table_name="ontology_relationship_contributions",
            postgresql_concurrently=True,
            if_exists=True,
        )
        op.drop_index(
            "ix_entity_relationships_project_tenant_updated",
            table_name="entity_relationships",
            postgresql_concurrently=True,
            if_exists=True,
        )
        op.drop_index(
            "ix_entities_project_tenant_active_updated",
            table_name="entities",
            postgresql_concurrently=True,
            if_exists=True,
        )
