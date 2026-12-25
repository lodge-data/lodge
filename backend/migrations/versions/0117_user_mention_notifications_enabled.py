"""user.mention_notifications_enabled

Revision ID: 0117
Revises: 0116
Create Date: 2026-04-28 00:00:00.000000

Per-user opt-out for ``@mention`` notifications. ``true`` (default)
means every @-mention by a project member generates an in_app
notification for the resolved
recipient. Setting the column to ``false`` removes the user from
:func:`backend.modules.comments.mentions.resolve_tokens_to_users`
output — no DomainEvent fan-out, no Notification row.

Why a column on ``users`` instead of a separate table:
  - Mirrors the existing per-user preference pattern
    (``theme_preference``, ``locale_preference``).
  - One row per user, no join overhead on every mention resolve.
  - The opt-out is global (not per-project) — a user who turns it
    off doesn't want to be paged from any project. A per-project
    table would add complexity for a use case (per-project muting)
    that nobody is asking for in v1.

NOT NULL with default true so existing rows take the opt-in
posture without a separate backfill step. The DB default also
guards against an INSERT path that forgets to set the column.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0117"
down_revision: Union[str, None] = "0116"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_column(table: str, column: str) -> bool:
    inspector = sa.inspect(op.get_bind())
    if not inspector.has_table(table):
        return False
    return any(c["name"] == column for c in inspector.get_columns(table))


def upgrade() -> None:
    if _has_column("users", "mention_notifications_enabled"):
        return
    op.add_column(
        "users",
        sa.Column(
            "mention_notifications_enabled",
            sa.Boolean(),
            nullable=False,
            server_default=sa.true(),
        ),
    )


def downgrade() -> None:
    if not _has_column("users", "mention_notifications_enabled"):
        return
    op.drop_column("users", "mention_notifications_enabled")
