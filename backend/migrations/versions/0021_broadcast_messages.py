"""add broadcast_messages table

Revision ID: 0021
Revises: 0020
Create Date: 2026-04-08 22:30:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0021"
down_revision: Union[str, None] = "0020"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "broadcast_messages",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("message", sa.String(2000), nullable=False),
        sa.Column(
            "severity",
            sa.String(16),
            nullable=False,
            server_default=sa.text("'info'"),
        ),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "dismissible",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("true"),
        ),
        sa.Column(
            "target_audience",
            sa.String(32),
            nullable=False,
            server_default=sa.text("'all'"),
        ),
        sa.Column(
            "created_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_broadcast_messages_severity", "broadcast_messages", ["severity"])
    op.create_index("ix_broadcast_messages_starts_at", "broadcast_messages", ["starts_at"])
    op.create_index("ix_broadcast_messages_ends_at", "broadcast_messages", ["ends_at"])
    op.create_index(
        "ix_broadcast_messages_target_audience",
        "broadcast_messages",
        ["target_audience"],
    )
    op.create_index("ix_broadcast_messages_created_by", "broadcast_messages", ["created_by"])


def downgrade() -> None:
    op.drop_index("ix_broadcast_messages_created_by", table_name="broadcast_messages")
    op.drop_index("ix_broadcast_messages_target_audience", table_name="broadcast_messages")
    op.drop_index("ix_broadcast_messages_ends_at", table_name="broadcast_messages")
    op.drop_index("ix_broadcast_messages_starts_at", table_name="broadcast_messages")
    op.drop_index("ix_broadcast_messages_severity", table_name="broadcast_messages")
    op.drop_table("broadcast_messages")
