"""Drop duplicated project ids from network projection child rows.

Revision ID: 0248
Revises: 0247
Create Date: 2026-06-02
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0248"
down_revision: Union[str, None] = "0247"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_column("network_graph_projection_edges", "project_id")
    op.drop_column("network_graph_projection_nodes", "project_id")


def downgrade() -> None:
    op.add_column(
        "network_graph_projection_nodes",
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.add_column(
        "network_graph_projection_edges",
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.execute(
        """
        UPDATE network_graph_projection_nodes nodes
        SET project_id = projections.project_id
        FROM network_graph_projections projections
        WHERE projections.id = nodes.projection_id
        """
    )
    op.execute(
        """
        UPDATE network_graph_projection_edges edges
        SET project_id = projections.project_id
        FROM network_graph_projections projections
        WHERE projections.id = edges.projection_id
        """
    )
    op.execute(
        """
        DELETE FROM network_graph_projection_nodes nodes
        WHERE nodes.project_id IS NULL
        """
    )
    op.execute(
        """
        DELETE FROM network_graph_projection_edges edges
        WHERE edges.project_id IS NULL
        """
    )
    op.alter_column("network_graph_projection_nodes", "project_id", nullable=False)
    op.alter_column("network_graph_projection_edges", "project_id", nullable=False)
