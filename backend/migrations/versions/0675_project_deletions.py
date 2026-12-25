"""Persist worker-backed project deletions.

Revision ID: 0675
Revises: 0674
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0675"
down_revision = "0674"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "project_deletions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("target_project_id", sa.Uuid(), nullable=False),
        sa.Column("project_name", sa.String(512), nullable=False),
        sa.Column("requested_by", sa.Uuid(), nullable=False),
        sa.Column("principal", postgresql.JSONB(), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("phase", sa.String(128), nullable=False),
        sa.Column("completed", sa.Integer(), nullable=False),
        sa.Column("total", sa.Integer(), nullable=False),
        sa.Column("cancel_requested_at", sa.DateTime(), nullable=True),
        sa.Column("cancel_requested", sa.Boolean(), nullable=False),
        sa.Column("storage_manifest", postgresql.JSONB(), nullable=False),
        sa.Column("files_completed", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("tables_completed", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("records_deleted", sa.Boolean(), nullable=False),
        sa.Column("database_pid", sa.Integer(), nullable=True),
        sa.Column("error_text", sa.Text(), nullable=True),
        sa.Column("completed_at", sa.DateTime(), nullable=True),
    )
    for column in (
        "lease_expires_at",
        "heartbeat_at",
        "progress_at",
        "deadline_at",
        "first_claimed_at",
        "last_dispatched_at",
        "dispatch_expires_at",
    ):
        op.add_column("project_deletions", sa.Column(column, sa.DateTime(timezone=True)))
    op.add_column("project_deletions", sa.Column("lease_token", sa.Uuid()))
    for column, type_ in (
        ("dispatch_count", sa.Integer()),
        ("attempt_count", sa.Integer()),
        ("work_units_done", sa.BigInteger()),
    ):
        op.add_column(
            "project_deletions", sa.Column(column, type_, nullable=False, server_default="0")
        )
    op.add_column("project_deletions", sa.Column("work_units_total", sa.BigInteger()))
    op.add_column("project_deletions", sa.Column("failure_kind", sa.String(32)))
    op.add_column("project_deletions", sa.Column("blocked_reason", sa.String(200)))
    op.create_index(
        "ix_project_deletions_run_lease_active",
        "project_deletions",
        ["lease_expires_at"],
        postgresql_where=sa.text("status IN ('queued', 'running', 'stalled', 'cancelling')"),
    )
    op.create_index(
        "ix_project_deletions_run_dispatch_active",
        "project_deletions",
        ["dispatch_expires_at"],
        postgresql_where=sa.text("status IN ('queued')"),
    )
    for column in ("tenant_id", "target_project_id", "requested_by"):
        op.create_index(f"ix_project_deletions_{column}", "project_deletions", [column])
    op.create_index(
        "uq_project_deletions_active",
        "project_deletions",
        ["target_project_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('queued', 'running', 'stalled', 'cancelling')"),
    )


def downgrade() -> None:
    op.drop_table("project_deletions")
