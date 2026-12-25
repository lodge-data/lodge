"""Trim asset edge lineage audit indexes.

Revision ID: 0291
Revises: 0290
Create Date: 2026-06-09
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "0291"
down_revision = "0290"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.drop_index(
            "ix_asset_edges_tenant_downstream_upstream_type",
            table_name="asset_edges",
            postgresql_concurrently=True,
            if_exists=True,
        )
        op.drop_index(
            "ix_asset_edges_created_by",
            table_name="asset_edges",
            postgresql_concurrently=True,
            if_exists=True,
        )
        op.drop_index(
            "ix_asset_edges_tenant_produces_lineage_cover",
            table_name="asset_edges",
            postgresql_concurrently=True,
            if_exists=True,
        )
        op.create_index(
            "ix_asset_edges_tenant_produces_lineage_cover",
            "asset_edges",
            ["tenant_id", "upstream_id", "downstream_id"],
            postgresql_concurrently=True,
            postgresql_where=sa.text(
                "upstream_kind = 'datatable' "
                "AND downstream_kind = 'entity' "
                "AND edge_type = 'produces'"
            ),
            if_not_exists=True,
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.drop_index(
            "ix_asset_edges_tenant_produces_lineage_cover",
            table_name="asset_edges",
            postgresql_concurrently=True,
            if_exists=True,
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
        op.create_index(
            "ix_asset_edges_created_by",
            "asset_edges",
            ["created_by"],
            postgresql_concurrently=True,
            if_not_exists=True,
        )
