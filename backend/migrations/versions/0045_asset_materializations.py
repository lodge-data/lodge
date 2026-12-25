"""create asset_materializations table

Revision ID: 0045
Revises: 0044
Create Date: 2026-04-18 18:00:00.000000

Append-only stream of materialization events per asset. Hot-path
query is "latest row for this asset" so the composite index on
``(asset_kind, asset_id, emitted_at)`` serves both freshness and
staleness work in one lookup.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0045"
down_revision: Union[str, None] = "0044"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def upgrade() -> None:
    if _has_table("asset_materializations"):
        return
    op.create_table(
        "asset_materializations",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("asset_kind", sa.String(length=64), nullable=False),
        sa.Column("asset_id", sa.Uuid(), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=True),
        sa.Column(
            "emitted_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("metadata_json", JSONB(), nullable=True),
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
        sa.ForeignKeyConstraint(["run_id"], ["pipeline_runs.id"]),
    )
    op.create_index(
        "ix_asset_materializations_tenant_id",
        "asset_materializations",
        ["tenant_id"],
    )
    op.create_index(
        "ix_asset_materializations_asset_emitted",
        "asset_materializations",
        ["tenant_id", "asset_kind", "asset_id", "emitted_at"],
    )
    op.create_index(
        "ix_asset_materializations_run_id",
        "asset_materializations",
        ["run_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_asset_materializations_run_id", table_name="asset_materializations")
    op.drop_index(
        "ix_asset_materializations_asset_emitted",
        table_name="asset_materializations",
    )
    op.drop_index(
        "ix_asset_materializations_tenant_id",
        table_name="asset_materializations",
    )
    op.drop_table("asset_materializations")
