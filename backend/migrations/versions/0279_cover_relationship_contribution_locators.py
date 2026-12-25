"""Cover relationship contribution locators for audit gates.

Revision ID: 0279
Revises: 0278
Create Date: 2026-06-07

Project-scale relationship audits aggregate active contribution support by
canonical relationship and now verify that every supported edge has granular
evidence locators. Keep that hot path index-coverable for large graphs.
"""

from __future__ import annotations

from alembic import op

# revision identifiers, used by Alembic.
revision = "0279"
down_revision = "0278"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.drop_index(
            "ix_rel_contrib_project_tenant_status_rel",
            table_name="ontology_relationship_contributions",
            postgresql_concurrently=True,
            if_exists=True,
        )
        op.create_index(
            "ix_rel_contrib_project_tenant_status_rel",
            "ontology_relationship_contributions",
            ["project_id", "tenant_id", "status", "relationship_id"],
            postgresql_concurrently=True,
            postgresql_include=["evidence_locator", "source_locator"],
            if_not_exists=True,
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.drop_index(
            "ix_rel_contrib_project_tenant_status_rel",
            table_name="ontology_relationship_contributions",
            postgresql_concurrently=True,
            if_exists=True,
        )
        op.create_index(
            "ix_rel_contrib_project_tenant_status_rel",
            "ontology_relationship_contributions",
            ["project_id", "tenant_id", "status", "relationship_id"],
            postgresql_concurrently=True,
            if_not_exists=True,
        )
