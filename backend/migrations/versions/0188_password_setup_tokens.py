"""password setup tokens and forced password change

Revision ID: 0188
Revises: 0187
Create Date: 2026-05-13 12:00:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0188"
down_revision: Union[str, None] = "0187"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column(
            "force_password_change",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )
    op.alter_column("users", "force_password_change", server_default=None)

    op.create_table(
        "password_setup_tokens",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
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
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_by_user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.UniqueConstraint("token_hash", name="uq_password_setup_tokens_token_hash"),
    )
    op.create_index(
        "ix_password_setup_tokens_user_id",
        "password_setup_tokens",
        ["user_id"],
    )
    op.create_index(
        "ix_password_setup_tokens_expires_at",
        "password_setup_tokens",
        ["expires_at"],
    )
    op.create_index(
        "ix_password_setup_tokens_used_at",
        "password_setup_tokens",
        ["used_at"],
    )
    op.create_index(
        "ix_password_setup_tokens_created_by_user_id",
        "password_setup_tokens",
        ["created_by_user_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_password_setup_tokens_created_by_user_id",
        table_name="password_setup_tokens",
    )
    op.drop_index("ix_password_setup_tokens_used_at", table_name="password_setup_tokens")
    op.drop_index(
        "ix_password_setup_tokens_expires_at",
        table_name="password_setup_tokens",
    )
    op.drop_index("ix_password_setup_tokens_user_id", table_name="password_setup_tokens")
    op.drop_table("password_setup_tokens")
    op.drop_column("users", "force_password_change")
