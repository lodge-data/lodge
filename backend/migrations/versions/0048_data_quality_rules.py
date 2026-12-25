"""create data_quality_rules table

Revision ID: 0048
Revises: 0047
Create Date: 2026-04-18 20:20:00.000000

Polymorphic ``(asset_kind, asset_id)`` rules table. The evaluator
runs each enabled row on a schedule and writes outcomes to
``quality_runs``. See ``backend/models/data_quality_rule.py`` for
the design rationale.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0048"
down_revision: Union[str, None] = "0047"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def upgrade() -> None:
    if _has_table("data_quality_rules"):
        return
    op.create_table(
        "data_quality_rules",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("asset_kind", sa.String(length=64), nullable=False),
        sa.Column("asset_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("rule_type", sa.String(length=64), nullable=False),
        sa.Column("config", JSONB(), nullable=True),
        sa.Column("description", sa.String(length=1024), nullable=True),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column(
            "created_by",
            sa.Uuid(),
            sa.ForeignKey("users.id"),
            nullable=True,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )
    op.create_index(
        "uq_dq_rule_asset_name",
        "data_quality_rules",
        ["tenant_id", "asset_kind", "asset_id", "name"],
        unique=True,
        postgresql_nulls_not_distinct=True,
    )
    op.create_index(
        "ix_dq_rule_asset",
        "data_quality_rules",
        ["tenant_id", "asset_kind", "asset_id"],
    )
    op.create_index(
        "ix_dq_rule_enabled",
        "data_quality_rules",
        ["tenant_id", "enabled"],
    )
    op.create_index(
        "ix_dq_rule_tenant_id",
        "data_quality_rules",
        ["tenant_id"],
    )
    op.create_index(
        "ix_dq_rule_created_by",
        "data_quality_rules",
        ["created_by"],
    )


def downgrade() -> None:
    op.drop_index("ix_dq_rule_created_by", table_name="data_quality_rules")
    op.drop_index("ix_dq_rule_tenant_id", table_name="data_quality_rules")
    op.drop_index("ix_dq_rule_enabled", table_name="data_quality_rules")
    op.drop_index("ix_dq_rule_asset", table_name="data_quality_rules")
    op.drop_index("uq_dq_rule_asset_name", table_name="data_quality_rules")
    op.drop_table("data_quality_rules")
