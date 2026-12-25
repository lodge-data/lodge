"""create retention_policies table

Revision ID: 0077
Revises: 0076
Create Date: 2026-04-20 01:30:00.000000

Per-asset-kind auto-archive policies. One row per
``(tenant_id, asset_kind)`` tuple; the scheduled retention task
walks enabled rows and archives matching assets.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0077"
down_revision: Union[str, None] = "0076"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def upgrade() -> None:
    if _has_table("retention_policies"):
        return
    op.create_table(
        "retention_policies",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("asset_kind", sa.String(length=64), nullable=False),
        sa.Column("archive_after_days", sa.Integer(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("description", sa.String(length=512), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=False),
        sa.Column("last_applied_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "last_archived_count",
            sa.Integer(),
            nullable=False,
            server_default="0",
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
        sa.CheckConstraint(
            "archive_after_days >= 1",
            name="ck_retention_policies_archive_days_positive",
        ),
        sa.UniqueConstraint(
            "tenant_id",
            "asset_kind",
            name="uq_retention_policies_tenant_kind",
            postgresql_nulls_not_distinct=True,
        ),
    )
    op.create_index(
        "ix_retention_policies_asset_kind",
        "retention_policies",
        ["asset_kind"],
    )


def downgrade() -> None:
    if _has_table("retention_policies"):
        op.drop_index(
            "ix_retention_policies_asset_kind",
            table_name="retention_policies",
        )
        op.drop_table("retention_policies")
