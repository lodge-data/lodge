"""Access change sets: agent-drafted access changes a person approves.

Creates ``access_change_sets`` with tenant row security installed like every
other tenant table. Rows are project authorization control plane on Main, so
the table has no branch column.

Revision ID: 0796
Revises: 0795
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from backend.core.db.tenant_policies import install_statements, tenant_tables

revision = "0796"
down_revision = "0795"
branch_labels = None
depends_on = None

_TABLE = "access_change_sets"


def _jsonb() -> postgresql.JSONB:
    return postgresql.JSONB(astext_type=sa.Text())


def upgrade() -> None:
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
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False, server_default=""),
        sa.Column("operations", _jsonb(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("idempotency_key", sa.String(length=200), nullable=True),
        sa.Column("request_digest", sa.String(length=64), nullable=False),
        sa.Column(
            "requested_by_user_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "requested_by_api_key_id",
            sa.Uuid(),
            sa.ForeignKey("api_keys.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("requested_via", sa.String(length=16), nullable=False),
        sa.Column(
            "input_request_id",
            sa.Uuid(),
            sa.ForeignKey("agent_input_requests.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("preview_job_id", sa.Uuid(), nullable=True),
        sa.Column(
            "decided_by_user_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decision_note", sa.Text(), nullable=True),
        sa.Column("applied_result", _jsonb(), nullable=True),
        sa.Column("inverse_operations", _jsonb(), nullable=True),
        sa.Column("pending_cleanup", _jsonb(), nullable=True),
        sa.Column(
            "reverted_by_user_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("reverted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('pending','applied','rejected','reverted')",
            name="ck_access_change_set_status",
        ),
        sa.CheckConstraint(
            "requested_via IN ('in_app_agent','api_key','mcp','session')",
            name="ck_access_change_set_channel",
        ),
    )
    op.create_index(f"ix_{_TABLE}_tenant_id", _TABLE, ["tenant_id"])
    op.create_index(
        "ix_access_change_sets_project_status", _TABLE, ["project_id", "status", "created_at"]
    )
    op.create_index(
        "ux_access_change_sets_idempotency",
        _TABLE,
        ["project_id", "idempotency_key"],
        unique=True,
        postgresql_where=sa.text("idempotency_key IS NOT NULL"),
    )
    op.create_index(
        "ix_access_change_sets_pending_cleanup",
        _TABLE,
        ["id"],
        postgresql_where=sa.text("pending_cleanup IS NOT NULL"),
    )
    for column in (
        "requested_by_user_id",
        "requested_by_api_key_id",
        "input_request_id",
        "decided_by_user_id",
        "reverted_by_user_id",
    ):
        op.create_index(f"ix_{_TABLE}_{column}", _TABLE, [column])

    for table in tenant_tables(op.get_bind()):
        if table.name == _TABLE:
            for statement in install_statements(table):
                op.execute(statement)


def downgrade() -> None:
    op.drop_table(_TABLE)
