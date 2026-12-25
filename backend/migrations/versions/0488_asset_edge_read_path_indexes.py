"""Add bounded asset lineage and citation read-path indexes.

Revision ID: 0488
Revises: 0487
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0488"
down_revision = "0487"
branch_labels = None
depends_on = None

_NON_PRODUCES = sa.text("edge_type <> 'produces'")


def upgrade() -> None:
    # asset_edges is a multi-million-row hot table. Lodge's established
    # autocommit/concurrent pattern keeps the migration from blocking active
    # materialization writers while each index is built.
    with op.get_context().autocommit_block():
        op.create_index(
            "ix_asset_edges_tenant_branch_downstream_traversal",
            "asset_edges",
            [
                "tenant_id",
                "project_branch_id",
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
            "ix_asset_edges_nonproduces_upstream_recent",
            "asset_edges",
            [
                "tenant_id",
                "project_branch_id",
                "upstream_kind",
                "upstream_id",
                "edge_type",
                "created_at",
                "id",
            ],
            postgresql_where=_NON_PRODUCES,
            postgresql_concurrently=True,
            if_not_exists=True,
        )
        op.create_index(
            "ix_asset_edges_nonproduces_downstream_recent",
            "asset_edges",
            [
                "tenant_id",
                "project_branch_id",
                "downstream_kind",
                "downstream_id",
                "edge_type",
                "created_at",
                "id",
            ],
            postgresql_where=_NON_PRODUCES,
            postgresql_concurrently=True,
            if_not_exists=True,
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        for index_name in (
            "ix_asset_edges_nonproduces_downstream_recent",
            "ix_asset_edges_nonproduces_upstream_recent",
            "ix_asset_edges_tenant_branch_downstream_traversal",
        ):
            op.drop_index(
                index_name,
                table_name="asset_edges",
                postgresql_concurrently=True,
                if_exists=True,
            )
