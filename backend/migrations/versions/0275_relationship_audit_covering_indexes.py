"""Add covering indexes for relationship audit summaries.

Revision ID: 0275
Revises: 0274
Create Date: 2026-06-06

Project-scale relationship audits run in read-only transactions, so they
cannot rely on temporary staging tables. Keep the aggregate and endpoint
integrity columns covered by project/tenant indexes to avoid full heap scans on
large ontology graphs.
"""

from __future__ import annotations

from alembic import op

# revision identifiers, used by Alembic.
revision = "0275"
down_revision = "0274"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.create_index(
            "ix_entity_relationships_project_tenant_audit_cover",
            "entity_relationships",
            ["project_id", "tenant_id"],
            postgresql_concurrently=True,
            postgresql_include=["source_locator", "projector_id"],
            if_not_exists=True,
        )
        op.create_index(
            "ix_entities_project_tenant_id_integrity_cover",
            "entities",
            ["project_id", "tenant_id", "id"],
            postgresql_concurrently=True,
            postgresql_include=["archived_at", "entity_type"],
            if_not_exists=True,
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.drop_index(
            "ix_entities_project_tenant_id_integrity_cover",
            table_name="entities",
            postgresql_concurrently=True,
            if_exists=True,
        )
        op.drop_index(
            "ix_entity_relationships_project_tenant_audit_cover",
            table_name="entity_relationships",
            postgresql_concurrently=True,
            if_exists=True,
        )
