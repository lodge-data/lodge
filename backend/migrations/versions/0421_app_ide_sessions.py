"""Add governed React app IDE session lifecycle state.

Revision ID: 0421
Revises: 0420
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0421"
down_revision = "0420"
branch_labels = None
depends_on = None

_TABLE = "app_ide_sessions"


def upgrade() -> None:
    op.create_table(
        _TABLE,
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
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
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "project_branch_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("project_branches.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column(
            "project_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("requested_workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "workspace_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("app_workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "created_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("sync_status", sa.String(length=32), nullable=False),
        sa.Column("sync_message", sa.Text(), nullable=True),
        sa.Column("workspace_revision", sa.Integer(), nullable=False),
        sa.Column("exchange_token_hash", sa.String(length=64), nullable=False),
        sa.Column("workspace_path", sa.String(length=2048), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("renewed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("stopped_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("workspace_revision >= 1", name="ck_app_ide_session_revision"),
        sa.CheckConstraint(
            "status IN ('active', 'stopped', 'failed')",
            name="ck_app_ide_session_status",
        ),
        sa.CheckConstraint(
            "sync_status IN ('materialized', 'saved', 'conflict', 'failed', 'stopped')",
            name="ck_app_ide_session_sync_status",
        ),
    )
    for column in (
        "tenant_id",
        "project_branch_id",
        "project_id",
        "requested_workspace_id",
        "workspace_id",
        "created_by",
        "status",
        "expires_at",
        "stopped_at",
    ):
        op.create_index(f"ix_{_TABLE}_{column}", _TABLE, [column])
    op.create_index(
        "ix_app_ide_sessions_active_lookup",
        _TABLE,
        ["requested_workspace_id", "created_by", "project_branch_id", "status"],
    )


def downgrade() -> None:
    op.drop_table(_TABLE)
