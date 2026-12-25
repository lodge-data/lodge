"""add network_mappings table

Revision ID: 0028
Revises: 0027
Create Date: 2026-04-16 00:00:00.000000

"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0028"
down_revision: Union[str, None] = "0027"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "network_mappings",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("display_name", sa.String(length=256), nullable=False),
        sa.Column("node_table_id", sa.Uuid(), nullable=False),
        sa.Column("edge_table_id", sa.Uuid(), nullable=True),
        sa.Column("node_id_col", sa.String(length=128), nullable=False),
        sa.Column("node_label_col", sa.String(length=128), nullable=True),
        sa.Column("edge_source_col", sa.String(length=128), nullable=False),
        sa.Column("edge_target_col", sa.String(length=128), nullable=False),
        sa.Column("edge_weight_col", sa.String(length=128), nullable=True),
        sa.Column("color_by_col", sa.String(length=128), nullable=True),
        sa.Column("size_by_col", sa.String(length=128), nullable=True),
        sa.Column("shape_by_col", sa.String(length=128), nullable=True),
        sa.Column(
            "filters",
            JSONB,
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["node_table_id"], ["data_tables.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["edge_table_id"], ["data_tables.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_network_mappings_project_id",
        "network_mappings",
        ["project_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_network_mappings_project_id", table_name="network_mappings")
    op.drop_table("network_mappings")
