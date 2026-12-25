"""create search_queries table

Revision ID: 0064
Revises: 0063
Create Date: 2026-04-19 02:25:00.000000

Append-only log of /api/search/assets invocations. Backs the
admin analytics dashboard. See backend/models/search_query.py.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0064"
down_revision: Union[str, None] = "0063"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def upgrade() -> None:
    if _has_table("search_queries"):
        return
    op.create_table(
        "search_queries",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column(
            "user_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("q", sa.String(length=512), nullable=False),
        sa.Column("filter_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("results_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("latency_ms", sa.Integer(), nullable=True),
        sa.Column(
            "emitted_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )
    op.create_index(
        "ix_search_query_user_id",
        "search_queries",
        ["user_id"],
    )
    op.create_index(
        "ix_search_query_emitted_at",
        "search_queries",
        ["emitted_at"],
    )
    op.create_index(
        "ix_search_query_tenant_emitted",
        "search_queries",
        ["tenant_id", "emitted_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_search_query_tenant_emitted", table_name="search_queries")
    op.drop_index("ix_search_query_emitted_at", table_name="search_queries")
    op.drop_index("ix_search_query_user_id", table_name="search_queries")
    op.drop_table("search_queries")
