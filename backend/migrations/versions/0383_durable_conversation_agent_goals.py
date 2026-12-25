"""Durable conversation agent goals.

Revision ID: 0383
Revises: 0382
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0383"
down_revision = "0382"
branch_labels = None
depends_on = None

_TABLE = "conversation_agent_goals"


def upgrade() -> None:
    op.create_table(
        _TABLE,
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column(
            "conversation_id",
            sa.Uuid(),
            sa.ForeignKey("conversations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "project_id",
            sa.Uuid(),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "user_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("objective", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="active"),
        sa.Column("token_budget", sa.BigInteger(), nullable=True),
        sa.Column("tokens_used", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("time_used_seconds", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("continuation_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("continuation_not_before", sa.DateTime(timezone=True), nullable=True),
        sa.Column("progress_message", sa.Text(), nullable=True),
        sa.Column("terminal_reason", sa.Text(), nullable=True),
        sa.Column("blocker_signature", sa.String(length=64), nullable=True),
        sa.Column("blocker_turn_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("blocker_last_turn_key", sa.String(length=128), nullable=True),
        sa.Column("simulation_environment_id", sa.Uuid(), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("blocked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("stopped_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ("
            "'active','paused','blocked','usage_limited',"
            "'budget_limited','complete','stopped'"
            ")",
            name="ck_conversation_agent_goals_status",
        ),
        sa.CheckConstraint(
            "token_budget IS NULL OR token_budget > 0",
            name="ck_conversation_agent_goals_positive_budget",
        ),
        sa.CheckConstraint(
            "tokens_used >= 0 AND time_used_seconds >= 0",
            name="ck_conversation_agent_goals_nonnegative_usage",
        ),
        sa.CheckConstraint(
            "blocker_turn_count >= 0 AND continuation_count >= 0",
            name="ck_conversation_agent_goals_nonnegative_counts",
        ),
    )
    op.create_index(
        "ix_conversation_agent_goals_conversation_id",
        _TABLE,
        ["conversation_id"],
        unique=False,
    )
    op.create_index("ix_conversation_agent_goals_project_id", _TABLE, ["project_id"])
    op.create_index("ix_conversation_agent_goals_user_id", _TABLE, ["user_id"])
    op.create_index("ix_conversation_agent_goals_status", _TABLE, ["status"])
    op.create_index(
        "ix_conversation_agent_goals_continuation_not_before",
        _TABLE,
        ["continuation_not_before"],
    )
    op.create_index(
        "ix_conversation_agent_goals_simulation_environment_id",
        _TABLE,
        ["simulation_environment_id"],
    )
    op.create_index(
        "ix_conversation_agent_goals_recovery",
        _TABLE,
        ["status", "continuation_not_before"],
    )
    op.create_index(
        "uq_conversation_agent_goals_unfinished",
        _TABLE,
        ["conversation_id"],
        unique=True,
        postgresql_where=sa.text(
            "status IN ("
            "'active','paused','blocked','usage_limited','budget_limited'"
            ")"
        ),
    )

    # Preserve every existing current goal before removing the JSON column.
    # conversation.id is a safe deterministic row id because this is a new
    # table with one row per conversation.
    op.execute(
        sa.text(
            """
            INSERT INTO conversation_agent_goals (
                id, created_at, updated_at, tenant_id, conversation_id,
                project_id, user_id, objective, status, progress_message,
                terminal_reason, completed_at, blocked_at, stopped_at
            )
            SELECT
                c.id,
                c.created_at,
                c.updated_at,
                COALESCE(c.tenant_id, p.tenant_id),
                c.id,
                c.project_id,
                c.user_id,
                c.agent_goal_state->>'objective',
                CASE
                    WHEN c.agent_goal_state->>'status' IN (
                        'active','paused','blocked','usage_limited',
                        'budget_limited','complete','stopped'
                    ) THEN c.agent_goal_state->>'status'
                    ELSE 'stopped'
                END,
                c.agent_goal_state->>'progress_message',
                c.agent_goal_state->>'terminal_reason',
                CASE WHEN c.agent_goal_state->>'status' = 'complete'
                    THEN c.updated_at ELSE NULL END,
                CASE WHEN c.agent_goal_state->>'status' = 'blocked'
                    THEN c.updated_at ELSE NULL END,
                CASE WHEN c.agent_goal_state->>'status' = 'stopped'
                    THEN c.updated_at ELSE NULL END
            FROM conversations c
            JOIN projects p ON p.id = c.project_id
            WHERE c.agent_goal_state IS NOT NULL
              AND NULLIF(BTRIM(c.agent_goal_state->>'objective'), '') IS NOT NULL
            """
        )
    )
    op.drop_column("conversations", "agent_goal_state")


def downgrade() -> None:
    op.add_column(
        "conversations",
        sa.Column("agent_goal_state", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.execute(
        sa.text(
            """
            UPDATE conversations c
            SET agent_goal_state = jsonb_build_object(
                'objective', g.objective,
                'status', g.status,
                'created_at', g.created_at,
                'updated_at', g.updated_at,
                'completed_at', g.completed_at,
                'blocked_at', g.blocked_at,
                'stopped_at', g.stopped_at,
                'terminal_reason', g.terminal_reason
            )
            FROM (
                SELECT DISTINCT ON (conversation_id) *
                FROM conversation_agent_goals
                ORDER BY conversation_id, created_at DESC, id DESC
            ) g
            WHERE g.conversation_id = c.id
            """
        )
    )
    op.drop_table(_TABLE)
