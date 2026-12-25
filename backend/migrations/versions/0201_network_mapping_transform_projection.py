"""network mapping transform projections

Revision ID: 0201
Revises: 0200
Create Date: 2026-05-18 00:00:00.000000

"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0201"
down_revision: Union[str, None] = "0200"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "network_mappings",
        sa.Column("source_transform_id", sa.Uuid(), nullable=True),
    )
    op.create_foreign_key(
        "network_mappings_source_transform_id_fkey",
        "network_mappings",
        "transforms",
        ["source_transform_id"],
        ["id"],
    )
    op.create_index(
        "ix_network_mappings_source_transform_id",
        "network_mappings",
        ["source_transform_id"],
    )
    op.create_index(
        "uq_network_mappings_source_transform_id",
        "network_mappings",
        ["source_transform_id"],
        unique=True,
        postgresql_where=sa.text("source_transform_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_network_mappings_source_transform_id", table_name="network_mappings")
    op.drop_index("ix_network_mappings_source_transform_id", table_name="network_mappings")
    op.drop_constraint(
        "network_mappings_source_transform_id_fkey",
        "network_mappings",
        type_="foreignkey",
    )
    op.drop_column("network_mappings", "source_transform_id")
