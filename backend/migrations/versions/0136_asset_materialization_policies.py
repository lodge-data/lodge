"""asset materialization policies

Revision ID: 0136
Revises: 0135
Create Date: 2026-04-30
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0136"
down_revision = "0135"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "asset_materialization_policies",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("asset_key", sa.String(length=128), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("freshness_sla_minutes", sa.Integer(), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"]),
        sa.ForeignKeyConstraint(["updated_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("asset_key"),
        sa.CheckConstraint(
            "freshness_sla_minutes IS NULL OR "
            "(freshness_sla_minutes >= 1 AND freshness_sla_minutes <= 5256000)",
            name="ck_asset_materialization_policy_sla_minutes",
        ),
    )
    op.create_index(
        "ix_asset_materialization_policies_asset_key",
        "asset_materialization_policies",
        ["asset_key"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_asset_materialization_policies_asset_key",
        table_name="asset_materialization_policies",
    )
    op.drop_table("asset_materialization_policies")
