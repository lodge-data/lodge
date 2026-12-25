"""user_asset_bookmarks

Revision ID: 0115
Revises: 0114
Create Date: 2026-04-28 00:00:00.000000

Per-user starring / favorites system. One row per (user, asset)
pair. Polymorphic asset reference matching the rest of the
cross-cutting tables — no FK on (asset_kind, asset_id) because
each kind lives in its own table.

Tenant-scoped via ``tenant_id`` (Phase-15 isolation). User-FK
cascades on user delete; on tenant delete the cascade is
handled by the user FK itself (users → tenants).
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0115"
down_revision: Union[str, None] = "0114"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def upgrade() -> None:
    if _has_table("user_asset_bookmarks"):
        return
    op.create_table(
        "user_asset_bookmarks",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("asset_kind", sa.String(length=64), nullable=False),
        sa.Column("asset_id", sa.Uuid(), nullable=False),
        sa.Column("note", sa.String(length=512), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            ondelete="CASCADE",
            name="fk_user_asset_bookmarks_user_id",
        ),
        sa.UniqueConstraint(
            "user_id",
            "asset_kind",
            "asset_id",
            name="uq_user_asset_bookmarks_user_asset",
        ),
    )
    op.create_index(
        "ix_user_asset_bookmarks_user_created",
        "user_asset_bookmarks",
        ["user_id", "created_at"],
    )
    op.create_index(
        "ix_user_asset_bookmarks_asset",
        "user_asset_bookmarks",
        ["asset_kind", "asset_id"],
    )


def downgrade() -> None:
    if not _has_table("user_asset_bookmarks"):
        return
    op.drop_index(
        "ix_user_asset_bookmarks_asset",
        table_name="user_asset_bookmarks",
        if_exists=True,
    )
    op.drop_index(
        "ix_user_asset_bookmarks_user_created",
        table_name="user_asset_bookmarks",
        if_exists=True,
    )
    op.drop_table("user_asset_bookmarks")
