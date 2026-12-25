"""asset_comments

Revision ID: 0116
Revises: 0115
Create Date: 2026-04-28 00:00:00.000000

Per-asset comment threads (flat — no nesting in this PR).
Polymorphic ``(asset_kind, asset_id)`` reference matching the
rest of the cross-cutting tables. Project-scoped via the
denormalized ``project_id`` column so the workspace activity
feed + per-project comment digest don't have to traverse the
asset row to filter.

Soft-delete via ``deleted_at`` so reply chains (a future
threading PR) won't break on parent-deleted. ``edited_at``
tracks the last edit for the UI's "edited" indicator.

The body is plain text — Markdown rendering is the frontend's
responsibility. We don't strip control chars at write time
because comments are author-controlled and rendered through
React's auto-escape; a future HTML-export path would need to
add the strip layer.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0116"
down_revision: Union[str, None] = "0115"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def upgrade() -> None:
    if _has_table("asset_comments"):
        return
    op.create_table(
        "asset_comments",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("asset_kind", sa.String(length=64), nullable=False),
        sa.Column("asset_id", sa.Uuid(), nullable=False),
        sa.Column("author_id", sa.Uuid(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("edited_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["author_id"],
            ["users.id"],
            ondelete="CASCADE",
            name="fk_asset_comments_author_id",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            ondelete="CASCADE",
            name="fk_asset_comments_project_id",
        ),
    )
    op.create_index(
        "ix_asset_comments_asset_created",
        "asset_comments",
        ["asset_kind", "asset_id", "created_at"],
    )
    op.create_index(
        "ix_asset_comments_project",
        "asset_comments",
        ["project_id"],
    )
    op.create_index(
        "ix_asset_comments_author",
        "asset_comments",
        ["author_id"],
    )


def downgrade() -> None:
    if not _has_table("asset_comments"):
        return
    op.drop_index(
        "ix_asset_comments_author",
        table_name="asset_comments",
        if_exists=True,
    )
    op.drop_index(
        "ix_asset_comments_project",
        table_name="asset_comments",
        if_exists=True,
    )
    op.drop_index(
        "ix_asset_comments_asset_created",
        table_name="asset_comments",
        if_exists=True,
    )
    op.drop_table("asset_comments")
