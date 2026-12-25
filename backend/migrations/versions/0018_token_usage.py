"""add token_usage table for LLM cost metering

Revision ID: 0018
Revises: 0017
Create Date: 2026-04-07 22:45:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0018"
down_revision: Union[str, None] = "0017"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "token_usage",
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
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("provider", sa.String(32), nullable=False),
        sa.Column("model_id", sa.String(128), nullable=False),
        sa.Column("input_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("output_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("input_cost_usd", sa.Float(), nullable=False, server_default="0.0"),
        sa.Column("output_cost_usd", sa.Float(), nullable=False, server_default="0.0"),
        sa.Column("total_cost_usd", sa.Float(), nullable=False, server_default="0.0"),
        sa.Column(
            "conversation_id",
            postgresql.UUID(as_uuid=True),
            nullable=True,
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_token_usage_user_id", "token_usage", ["user_id"])
    op.create_index("ix_token_usage_provider", "token_usage", ["provider"])
    op.create_index("ix_token_usage_model_id", "token_usage", ["model_id"])
    op.create_index("ix_token_usage_total_cost_usd", "token_usage", ["total_cost_usd"])
    op.create_index("ix_token_usage_conversation_id", "token_usage", ["conversation_id"])
    op.create_index(
        "ix_token_usage_user_created_at",
        "token_usage",
        ["user_id", sa.text("created_at DESC")],
    )


def downgrade() -> None:
    op.drop_index("ix_token_usage_user_created_at", table_name="token_usage")
    op.drop_index("ix_token_usage_conversation_id", table_name="token_usage")
    op.drop_index("ix_token_usage_total_cost_usd", table_name="token_usage")
    op.drop_index("ix_token_usage_model_id", table_name="token_usage")
    op.drop_index("ix_token_usage_provider", table_name="token_usage")
    op.drop_index("ix_token_usage_user_id", table_name="token_usage")
    op.drop_table("token_usage")
