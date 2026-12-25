"""Agent search exploration records.

One row per agent search call: query, options, ranked frontier (top-50
with scores/signals), per-source candidate counts. Conversation-scoped so
runs roll up to a coverage report (frontier / read / cited) — the
retrieval-defensibility record described in
docs/architecture/lodge-search.md.

Revision ID: 0301
Revises: 0300
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0313"
down_revision = "0312"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "agent_search_explorations",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "project_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("conversation_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("query", sa.String(length=512), nullable=False),
        sa.Column(
            "tool_name",
            sa.String(length=64),
            nullable=False,
            server_default="search_project_assets",
        ),
        sa.Column(
            "options",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default="{}",
        ),
        sa.Column("frontier_size", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "source_counts",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default="{}",
        ),
        sa.Column(
            "frontier",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default="[]",
        ),
    )
    op.create_index(
        "ix_agent_search_explorations_tenant_id",
        "agent_search_explorations",
        ["tenant_id"],
    )
    op.create_index(
        "ix_agent_search_explorations_project_id",
        "agent_search_explorations",
        ["project_id"],
    )
    op.create_index(
        "ix_agent_search_exploration_project_created",
        "agent_search_explorations",
        ["tenant_id", "project_id", "created_at"],
    )
    op.create_index(
        "ix_agent_search_exploration_conversation",
        "agent_search_explorations",
        ["conversation_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_table("agent_search_explorations")
