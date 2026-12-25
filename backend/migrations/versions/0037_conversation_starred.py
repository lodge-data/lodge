"""Add starred flag to conversations.

Revision ID: 0037
Revises: 0036
Create Date: 2026-04-17

Lets users pin/favorite conversations.  Indexed on (user_id, starred)
because the sidebar query filters starred within the caller's rows
before sorting by updated_at.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0037"
down_revision: Union[str, None] = "0036"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "conversations",
        sa.Column(
            "starred",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )
    op.create_index(
        "ix_conversations_user_starred",
        "conversations",
        ["user_id", "starred"],
    )


def downgrade() -> None:
    op.drop_index("ix_conversations_user_starred", table_name="conversations")
    op.drop_column("conversations", "starred")
