"""Add indexes for large ontology audit paths.

Revision ID: 0271
Revises: 0270
Create Date: 2026-06-06

These tables are hot during project-scale ontology runs. Build the
indexes concurrently so upgrading a large tenant does not block writers
or deadlock with active projection workers.
"""

from __future__ import annotations

from alembic import op

# revision identifiers, used by Alembic.
revision = "0271"
down_revision = "0270"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.create_index(
            "ix_entities_project_tenant_active_type",
            "entities",
            ["project_id", "tenant_id", "archived_at", "entity_type"],
            postgresql_concurrently=True,
            if_not_exists=True,
        )
        op.create_index(
            "ix_entities_project_tenant_source_asset",
            "entities",
            [
                "project_id",
                "tenant_id",
                "source_asset_kind",
                "source_asset_id",
                "archived_at",
                "id",
            ],
            postgresql_concurrently=True,
            if_not_exists=True,
        )
        op.create_index(
            "ix_entity_relationships_project_tenant",
            "entity_relationships",
            ["project_id", "tenant_id"],
            postgresql_concurrently=True,
            if_not_exists=True,
        )
        op.create_index(
            "ix_entity_tabular_contrib_project_tenant",
            "entity_tabular_contributions",
            ["project_id", "tenant_id"],
            postgresql_concurrently=True,
            if_not_exists=True,
        )
        op.create_index(
            "ix_asset_edges_tenant_downstream_upstream_type",
            "asset_edges",
            [
                "tenant_id",
                "downstream_kind",
                "downstream_id",
                "upstream_kind",
                "upstream_id",
                "edge_type",
            ],
            postgresql_concurrently=True,
            if_not_exists=True,
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.drop_index(
            "ix_asset_edges_tenant_downstream_upstream_type",
            table_name="asset_edges",
            postgresql_concurrently=True,
            if_exists=True,
        )
        op.drop_index(
            "ix_entity_tabular_contrib_project_tenant",
            table_name="entity_tabular_contributions",
            postgresql_concurrently=True,
            if_exists=True,
        )
        op.drop_index(
            "ix_entity_relationships_project_tenant",
            table_name="entity_relationships",
            postgresql_concurrently=True,
            if_exists=True,
        )
        op.drop_index(
            "ix_entities_project_tenant_source_asset",
            table_name="entities",
            postgresql_concurrently=True,
            if_exists=True,
        )
        op.drop_index(
            "ix_entities_project_tenant_active_type",
            table_name="entities",
            postgresql_concurrently=True,
            if_exists=True,
        )
