"""Add bound_data_table_id to superset_dashboard_workspaces.

Revision ID: 0212
Revises: 0211
Create Date: 2026-05-19 21:00:00.000000

Superset workspaces can bind to a Lodge DataTable so
the API can (a) auto-create a Superset dataset for that table, (b) record
DataTable -> SupersetDashboardWorkspace lineage, and (c) carry a per-dataset
RLS clause in the minted guest token.

The column is nullable -- existing rows have no binding and that's a valid
state (the dashboard was authored directly in Superset's SQL Lab without
going through Lodge's binding flow). ``ON DELETE SET NULL`` mirrors how
the rest of the asset graph handles a deleted upstream DataTable without
orphaning the dependent workspace row.

Idempotent so a re-run on a partially-applied DB is a no-op.

The revision id was bumped from ``"0211"`` (which collided with the
``ai_agent_transform_operation`` migration that landed on main in
parallel) to ``"0212"`` so alembic sees a single linear head.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0212"
down_revision: Union[str, None] = "0211"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_column(table: str, column: str) -> bool:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if not inspector.has_table(table):
        return False
    return column in {c["name"] for c in inspector.get_columns(table)}


def upgrade() -> None:
    if _has_column("superset_dashboard_workspaces", "bound_data_table_id"):
        return
    op.add_column(
        "superset_dashboard_workspaces",
        sa.Column(
            "bound_data_table_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("data_tables.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.create_index(
        "ix_superset_dashboard_workspaces_bound_data_table_id",
        "superset_dashboard_workspaces",
        ["bound_data_table_id"],
    )


def downgrade() -> None:
    if not _has_column("superset_dashboard_workspaces", "bound_data_table_id"):
        return
    op.drop_index(
        "ix_superset_dashboard_workspaces_bound_data_table_id",
        table_name="superset_dashboard_workspaces",
    )
    op.drop_column("superset_dashboard_workspaces", "bound_data_table_id")
