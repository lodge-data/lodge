"""asset_comments.parent_id

Revision ID: 0118
Revises: 0117
Create Date: 2026-04-28 00:00:00.000000

Adds nullable ``parent_id`` self-FK on ``asset_comments`` for
single-level threading (Slack-parity reply UX). Service layer
enforces depth-1 (a reply to a reply is rejected); the column
itself is just a pointer, so a future "deeper threading" feature
could relax the validation without touching the column.

ON DELETE SET NULL on the self-FK so a hard-deleted parent
doesn't cascade-blow away its child replies. We soft-delete via
``deleted_at`` in the application path (preserves audit + lets
the UI render "deleted parent" placeholders). Hard-deleted parent
rows must not cascade-delete child replies.

Index ``(asset_kind, asset_id, parent_id, created_at)`` matches
the read pattern: list a thread's replies, oldest-first, scoped
to one asset. The existing ``ix_asset_comments_asset_created``
covers top-level comments without a parent_id filter.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0118"
down_revision: Union[str, None] = "0117"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_column(table: str, column: str) -> bool:
    inspector = sa.inspect(op.get_bind())
    if not inspector.has_table(table):
        return False
    return any(c["name"] == column for c in inspector.get_columns(table))


def _has_index(table: str, name: str) -> bool:
    inspector = sa.inspect(op.get_bind())
    if not inspector.has_table(table):
        return False
    return any(idx["name"] == name for idx in inspector.get_indexes(table))


def upgrade() -> None:
    if not _has_column("asset_comments", "parent_id"):
        op.add_column(
            "asset_comments",
            sa.Column(
                "parent_id",
                sa.dialects.postgresql.UUID(as_uuid=True),
                sa.ForeignKey("asset_comments.id", ondelete="SET NULL"),
                nullable=True,
            ),
        )
    if not _has_index("asset_comments", "ix_asset_comments_parent"):
        op.create_index(
            "ix_asset_comments_parent",
            "asset_comments",
            ["asset_kind", "asset_id", "parent_id", "created_at"],
        )


def downgrade() -> None:
    if _has_index("asset_comments", "ix_asset_comments_parent"):
        op.drop_index("ix_asset_comments_parent", table_name="asset_comments")
    if _has_column("asset_comments", "parent_id"):
        op.drop_column("asset_comments", "parent_id")
