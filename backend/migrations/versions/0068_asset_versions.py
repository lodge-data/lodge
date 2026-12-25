"""create asset_versions table

Revision ID: 0068
Revises: 0067
Create Date: 2026-04-19 12:45:00.000000

Polymorphic point-in-time snapshots of any asset (datatables,
documents, qualitative workspaces, etc.). One row per (kind, id,
version_number); ``version_number`` is monotonic per asset,
starting at 1. ``snapshot`` is a JSONB blob whose shape is owned
by the per-kind recorder (PRs 12.2 / 12.3) — this table is the
generic storage + indexing layer.

The ``(asset_kind, asset_id, version_number)`` unique constraint
prevents two concurrent writers from assigning the same version
number to different snapshots of the same asset.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0068"
down_revision: Union[str, None] = "0067"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def upgrade() -> None:
    if _has_table("asset_versions"):
        return
    op.create_table(
        "asset_versions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("asset_kind", sa.String(length=64), nullable=False),
        sa.Column("asset_id", sa.Uuid(), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("snapshot", JSONB(), nullable=False),
        sa.Column("label", sa.String(length=256), nullable=True),
        sa.Column(
            "created_by",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint(
            "asset_kind",
            "asset_id",
            "version_number",
            name="uq_asset_version_number",
        ),
    )
    # Primary read path: list newest-first for a given asset.
    op.create_index(
        "ix_asset_versions_asset_version_desc",
        "asset_versions",
        ["asset_kind", "asset_id", sa.text("version_number DESC")],
    )
    op.create_index("ix_asset_versions_tenant_id", "asset_versions", ["tenant_id"])
    op.create_index("ix_asset_versions_created_by", "asset_versions", ["created_by"])


def downgrade() -> None:
    # Symmetric idempotence — don't crash if the upgrade was a
    # no-op on a partial deploy.
    if not _has_table("asset_versions"):
        return
    op.drop_index("ix_asset_versions_created_by", table_name="asset_versions")
    op.drop_index("ix_asset_versions_tenant_id", table_name="asset_versions")
    op.drop_index("ix_asset_versions_asset_version_desc", table_name="asset_versions")
    op.drop_table("asset_versions")
