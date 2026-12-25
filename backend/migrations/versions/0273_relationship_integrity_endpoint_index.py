"""Add covering indexes for relationship integrity audits.

Revision ID: 0273
Revises: 0272
Create Date: 2026-06-06

Project-scale relationship integrity checks filter relationships and
relationship contributions by project/tenant before validating endpoint
scope, type definitions, and contribution support. Keep endpoint/type
and contribution relationship-id columns in project-scoped btree ranges
so read-only audits do not fall back to large heap scans.
"""

from __future__ import annotations

from alembic import op

# revision identifiers, used by Alembic.
revision = "0273"
down_revision = "0272"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.create_index(
            "ix_entity_relationships_project_tenant_endpoints_type",
            "entity_relationships",
            [
                "project_id",
                "tenant_id",
                "from_entity_id",
                "to_entity_id",
                "relationship_type",
            ],
            postgresql_concurrently=True,
            if_not_exists=True,
        )
        op.create_index(
            "ix_entity_relationships_project_tenant_id",
            "entity_relationships",
            ["project_id", "tenant_id", "id"],
            postgresql_concurrently=True,
            if_not_exists=True,
        )
        op.create_index(
            "ix_rel_contrib_project_tenant_status_rel",
            "ontology_relationship_contributions",
            ["project_id", "tenant_id", "status", "relationship_id"],
            postgresql_concurrently=True,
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
        op.drop_index(
            "ix_entity_relationships_project_tenant_id",
            table_name="entity_relationships",
            postgresql_concurrently=True,
            if_exists=True,
        )
        op.drop_index(
            "ix_entity_relationships_project_tenant_endpoints_type",
            table_name="entity_relationships",
            postgresql_concurrently=True,
            if_exists=True,
        )
