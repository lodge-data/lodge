"""asset_comments project-count covering index

Revision ID: 0119
Revises: 0118
Create Date: 2026-04-28 00:00:00.000000

The new ``GET /api/projects/{pid}/comments/counts`` endpoint runs:

  SELECT asset_kind, asset_id, count(*)
  FROM asset_comments
  WHERE project_id = ? AND deleted_at IS NULL
  GROUP BY asset_kind, asset_id
  ORDER BY asset_kind, asset_id;

Without this index Postgres falls back to a sequential scan
filtered by project_id (the existing ``ix_asset_comments_project``
covers project filtering but not the deleted_at predicate or the
GROUP BY columns). On a large deployment this becomes a full-
project sequential scan on every workspace-page render — a real
DoS surface for chatty projects.

A composite ``(project_id, deleted_at, asset_kind, asset_id)`` lets
Postgres use an index-only scan: filter project_id + deleted_at on
the leading columns, then aggregate on the trailing columns
already in index order — no separate sort step.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0119"
down_revision: Union[str, None] = "0118"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_index(table: str, name: str) -> bool:
    inspector = sa.inspect(op.get_bind())
    if not inspector.has_table(table):
        return False
    return any(idx["name"] == name for idx in inspector.get_indexes(table))


def upgrade() -> None:
    if _has_index("asset_comments", "ix_asset_comments_project_count"):
        return
    op.create_index(
        "ix_asset_comments_project_count",
        "asset_comments",
        ["project_id", "deleted_at", "asset_kind", "asset_id"],
    )


def downgrade() -> None:
    if not _has_index("asset_comments", "ix_asset_comments_project_count"):
        return
    op.drop_index("ix_asset_comments_project_count", table_name="asset_comments")
