"""add llm_models registry table

Revision ID: 0014
Revises: 0013
Create Date: 2026-04-07 12:00:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0014"
down_revision: Union[str, None] = "0013"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "llm_models",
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
        sa.Column("provider", sa.String(64), nullable=False),
        sa.Column("model_id", sa.String(256), nullable=False),
        sa.Column("display_name", sa.String(256), nullable=False),
        sa.Column("context_window", sa.Integer(), nullable=True),
        sa.Column("input_price_per_1m", sa.Float(), nullable=True),
        sa.Column("output_price_per_1m", sa.Float(), nullable=True),
        sa.Column(
            "supports_tools",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
        sa.Column(
            "supports_embedding",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
        sa.Column(
            "client_type",
            sa.String(32),
            nullable=False,
            server_default=sa.text("'openai_compat'"),
        ),
        sa.Column(
            "source",
            sa.String(32),
            nullable=False,
            server_default=sa.text("'builtin'"),
        ),
        sa.Column(
            "enabled",
            sa.Boolean(),
            nullable=False,
            server_default=sa.true(),
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("provider", "model_id", name="uq_llm_models_provider_id"),
    )
    op.create_index("ix_llm_models_provider", "llm_models", ["provider"])


def downgrade() -> None:
    op.drop_index("ix_llm_models_provider", table_name="llm_models")
    op.drop_table("llm_models")
