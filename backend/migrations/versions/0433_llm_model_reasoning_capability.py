"""Declare whether an LLM model accepts reasoning request parameters.

Revision ID: 0433
Revises: 0432
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0433"
down_revision = "0432"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "llm_models",
        sa.Column(
            "supports_reasoning",
            sa.Boolean(),
            server_default=sa.false(),
            nullable=False,
        ),
    )
    op.execute(
        sa.text("UPDATE llm_models SET supports_reasoning = true WHERE provider = 'chatgpt_codex'")
    )
    op.alter_column("llm_models", "supports_reasoning", server_default=None)


def downgrade() -> None:
    op.drop_column("llm_models", "supports_reasoning")
