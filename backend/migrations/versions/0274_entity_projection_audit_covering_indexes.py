"""Add covering indexes for entity projection audits.

Revision ID: 0274
Revises: 0273
Create Date: 2026-06-06

Project-scale entity projection audits summarize tabular contributions,
lineage edge coverage, and identifier claim namespaces. These checks are
read-only health gates, so keep their filter and aggregate columns in
covering indexes to avoid multi-second heap scans on large projects.
"""

from __future__ import annotations

from alembic import op

# revision identifiers, used by Alembic.
revision = "0274"
down_revision = "0273"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.create_index(
            "ix_entity_tabular_contrib_project_tenant_audit_cover",
            "entity_tabular_contributions",
            ["project_id", "tenant_id"],
            postgresql_concurrently=True,
            postgresql_include=["entity_id", "relationship_id", "error"],
            if_not_exists=True,
        )
        op.create_index(
            "ix_asset_edges_tenant_produces_lineage_cover",
            "asset_edges",
            [
                "tenant_id",
                "upstream_kind",
                "downstream_kind",
                "edge_type",
                "upstream_id",
                "downstream_id",
            ],
            postgresql_concurrently=True,
            postgresql_include=["id", "locator"],
            if_not_exists=True,
        )
        op.create_index(
            "ix_identifier_claims_project_tenant_type_ns_cover",
            "entity_identifier_claims",
            [
                "project_id",
                "tenant_id",
                "revoked_at",
                "entity_type_name",
                "namespace_name",
                "entity_id",
            ],
            postgresql_concurrently=True,
            postgresql_include=["source_locator"],
            if_not_exists=True,
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.drop_index(
            "ix_identifier_claims_project_tenant_type_ns_cover",
            table_name="entity_identifier_claims",
            postgresql_concurrently=True,
            if_exists=True,
        )
        op.drop_index(
            "ix_asset_edges_tenant_produces_lineage_cover",
            table_name="asset_edges",
            postgresql_concurrently=True,
            if_exists=True,
        )
        op.drop_index(
            "ix_entity_tabular_contrib_project_tenant_audit_cover",
            table_name="entity_tabular_contributions",
            postgresql_concurrently=True,
            if_exists=True,
        )
