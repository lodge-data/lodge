"""Persist durable-goal artifact evidence across turns.

Revision ID: 0416
Revises: 0415
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0416"
down_revision = "0415"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "conversation_agent_goals",
        sa.Column(
            "produced_artifacts",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
    )


def downgrade() -> None:
    op.drop_column("conversation_agent_goals", "produced_artifacts")
