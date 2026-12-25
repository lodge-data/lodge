"""add mode column to conversations

Revision ID: 0029
Revises: 0028
Create Date: 2026-04-16 18:00:00.000000

Adds the per-conversation Research/Build mode flag. Default ``research``
so existing conversations land in the narrower, publications-only tool
surface; users switch to ``build`` explicitly when they want the full
registry (SQL-exec + control tools).
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0029"
down_revision: Union[str, None] = "0028"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "conversations",
        sa.Column(
            "mode",
            sa.Text(),
            nullable=False,
            server_default="research",
        ),
    )
    op.create_check_constraint(
        "ck_conversations_mode",
        "conversations",
        "mode IN ('research', 'build')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_conversations_mode", "conversations", type_="check")
    op.drop_column("conversations", "mode")
