"""Guided setup: decision cards and the engagement's chosen agent.

Creates ``agent_input_requests`` (tenant row security installed like every
other tenant table, unbranched with a NULL-only branch column) and adds the
nullable ``agent_engagements.agent_choice``.

Revision ID: 0657
Revises: 0655
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from backend.core.db.tenant_policies import install_statements, tenant_tables

revision = "0657"
down_revision = "0655"
branch_labels = None
depends_on = None

_TABLE = "agent_input_requests"


def _jsonb() -> postgresql.JSONB:
    return postgresql.JSONB(astext_type=sa.Text())


def upgrade():
    op.add_column(
        "agent_engagements",
        sa.Column("agent_choice", sa.String(length=32), nullable=True),
    )
    op.create_check_constraint(
        "ck_agent_engagement_agent_choice",
        "agent_engagements",
        "agent_choice IS NULL OR agent_choice IN ('built_in','coding_agent','chat_assistant')",
    )

    op.create_table(
        _TABLE,
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column(
            "project_id",
            sa.Uuid(),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "project_branch_id",
            sa.Uuid(),
            sa.ForeignKey("project_branches.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "engagement_id",
            sa.Uuid(),
            sa.ForeignKey("agent_engagements.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("body", sa.Text(), nullable=False, server_default=""),
        sa.Column("options", _jsonb(), nullable=False, server_default="[]"),
        sa.Column("default_value", _jsonb(), nullable=True),
        sa.Column("connector_type", sa.String(length=64), nullable=True),
        sa.Column("payload", _jsonb(), nullable=False, server_default="{}"),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("answer", _jsonb(), nullable=True),
        sa.Column(
            "requested_by_user_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "requested_by_api_key_id",
            sa.Uuid(),
            sa.ForeignKey("api_keys.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("requested_via", sa.String(length=16), nullable=False),
        sa.Column(
            "conversation_id",
            sa.Uuid(),
            sa.ForeignKey("conversations.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("requested_event_id", sa.Uuid(), nullable=True),
        sa.Column(
            "answered_by_user_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("answered_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "kind IN ('choose','confirm','connect','free_text','invite')",
            name="ck_agent_input_request_kind",
        ),
        sa.CheckConstraint(
            "status IN ('pending','answered','dismissed')",
            name="ck_agent_input_request_status",
        ),
        sa.CheckConstraint(
            "requested_via IN ('in_app_agent','api_key','mcp','session')",
            name="ck_agent_input_request_channel",
        ),
        sa.CheckConstraint(
            "(kind = 'connect') = (connector_type IS NOT NULL)",
            name="ck_agent_input_request_connector_type",
        ),
        sa.CheckConstraint("project_branch_id IS NULL", name="ck_agent_input_requests_unbranched"),
    )
    op.create_index(f"ix_{_TABLE}_tenant_id", _TABLE, ["tenant_id"])
    op.create_index(
        "ix_agent_input_requests_project_status",
        _TABLE,
        ["project_id", "status", "created_at"],
    )
    for column in (
        "project_branch_id",
        "engagement_id",
        "requested_by_user_id",
        "requested_by_api_key_id",
        "conversation_id",
        "answered_by_user_id",
    ):
        op.create_index(f"ix_{_TABLE}_{column}", _TABLE, [column])

    for table in tenant_tables(op.get_bind()):
        if table.name == _TABLE:
            for statement in install_statements(table):
                op.execute(statement)


def downgrade():
    op.drop_table(_TABLE)
    op.drop_constraint("ck_agent_engagement_agent_choice", "agent_engagements", type_="check")
    op.drop_column("agent_engagements", "agent_choice")
