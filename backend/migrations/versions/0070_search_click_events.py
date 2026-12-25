"""create search_click_events table

Revision ID: 0070
Revises: 0069
Create Date: 2026-04-19 20:40:00.000000

Append-only log of clicks against search result lists. Mirrors
search_queries in shape and indexing so admin analytics can compute
per-query CTR via a
``(user_id, q)`` join without a hard FK (query log may be
retention-pruned).
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0070"
down_revision: Union[str, None] = "0069"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def upgrade() -> None:
    if _has_table("search_click_events"):
        return
    op.create_table(
        "search_click_events",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column(
            "user_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("q", sa.String(length=512), nullable=False),
        sa.Column("clicked_kind", sa.String(length=64), nullable=False),
        sa.Column("clicked_id", sa.Uuid(), nullable=False),
        sa.Column("clicked_rank", sa.Integer(), nullable=False, server_default="1"),
        sa.Column(
            "emitted_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )
    op.create_index(
        "ix_search_click_user_id",
        "search_click_events",
        ["user_id"],
    )
    op.create_index(
        "ix_search_click_emitted_at",
        "search_click_events",
        ["emitted_at"],
    )
    op.create_index(
        "ix_search_click_tenant_emitted",
        "search_click_events",
        ["tenant_id", "emitted_at"],
    )
    op.create_index(
        "ix_search_click_user_q",
        "search_click_events",
        ["user_id", "q"],
    )


def downgrade() -> None:
    op.drop_index("ix_search_click_user_q", table_name="search_click_events")
    op.drop_index("ix_search_click_tenant_emitted", table_name="search_click_events")
    op.drop_index("ix_search_click_emitted_at", table_name="search_click_events")
    op.drop_index("ix_search_click_user_id", table_name="search_click_events")
    op.drop_table("search_click_events")
