"""Add data-analysis notebook schedules and runs.

Revision ID: 0140
Revises: 0139
Create Date: 2026-05-01 13:15:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0140"
down_revision: Union[str, None] = "0139"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "data_analysis_notebook_schedules",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("archived_at", sa.DateTime(), nullable=True),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("notebook_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("name", sa.String(length=256), nullable=False),
        sa.Column("cron", sa.String(length=128), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column(
            "tenant_secret_keys",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("created_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("last_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_status", sa.String(length=16), nullable=True),
        sa.Column("last_error", sa.String(length=2048), nullable=True),
        sa.Column("next_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["created_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(
            ["notebook_id"], ["data_analysis_notebooks.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
    )
    op.create_index(
        "ix_data_analysis_notebook_schedules_archived_at",
        "data_analysis_notebook_schedules",
        ["archived_at"],
    )
    op.create_index(
        "ix_data_analysis_notebook_schedules_enabled",
        "data_analysis_notebook_schedules",
        ["enabled"],
    )
    op.create_index(
        "ix_data_analysis_notebook_schedules_next_run_at",
        "data_analysis_notebook_schedules",
        ["next_run_at"],
    )
    op.create_index(
        "ix_data_analysis_notebook_schedules_notebook_id",
        "data_analysis_notebook_schedules",
        ["notebook_id"],
    )
    op.create_index(
        "ix_data_analysis_notebook_schedules_project_id",
        "data_analysis_notebook_schedules",
        ["project_id"],
    )
    op.create_index(
        "ix_data_analysis_notebook_schedules_tenant_id",
        "data_analysis_notebook_schedules",
        ["tenant_id"],
    )
    op.create_index(
        "ix_notebook_schedules_notebook_enabled",
        "data_analysis_notebook_schedules",
        ["notebook_id", "enabled", "archived_at"],
    )

    op.create_table(
        "data_analysis_notebook_runs",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("notebook_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("schedule_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("trigger_type", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("triggered_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "tenant_secret_keys",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("cell_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error", sa.String(length=2048), nullable=True),
        sa.Column(
            "logs",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'running', 'success', 'failure')",
            name="ck_notebook_runs_status",
        ),
        sa.CheckConstraint(
            "trigger_type IN ('manual', 'scheduled')",
            name="ck_notebook_runs_trigger_type",
        ),
        sa.ForeignKeyConstraint(
            ["notebook_id"], ["data_analysis_notebooks.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["schedule_id"], ["data_analysis_notebook_schedules.id"]),
        sa.ForeignKeyConstraint(["triggered_by_user_id"], ["users.id"], ondelete="SET NULL"),
    )
    op.create_index(
        "ix_data_analysis_notebook_runs_notebook_id",
        "data_analysis_notebook_runs",
        ["notebook_id"],
    )
    op.create_index(
        "ix_data_analysis_notebook_runs_project_id",
        "data_analysis_notebook_runs",
        ["project_id"],
    )
    op.create_index(
        "ix_data_analysis_notebook_runs_schedule_id",
        "data_analysis_notebook_runs",
        ["schedule_id"],
    )
    op.create_index(
        "ix_data_analysis_notebook_runs_status",
        "data_analysis_notebook_runs",
        ["status"],
    )
    op.create_index(
        "ix_data_analysis_notebook_runs_tenant_id",
        "data_analysis_notebook_runs",
        ["tenant_id"],
    )
    op.create_index(
        "ix_notebook_runs_notebook_created",
        "data_analysis_notebook_runs",
        ["notebook_id", "created_at"],
    )
    op.create_index(
        "ix_notebook_runs_schedule_created",
        "data_analysis_notebook_runs",
        ["schedule_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_notebook_runs_schedule_created", table_name="data_analysis_notebook_runs")
    op.drop_index("ix_notebook_runs_notebook_created", table_name="data_analysis_notebook_runs")
    op.drop_index(
        "ix_data_analysis_notebook_runs_tenant_id", table_name="data_analysis_notebook_runs"
    )
    op.drop_index("ix_data_analysis_notebook_runs_status", table_name="data_analysis_notebook_runs")
    op.drop_index(
        "ix_data_analysis_notebook_runs_schedule_id", table_name="data_analysis_notebook_runs"
    )
    op.drop_index(
        "ix_data_analysis_notebook_runs_project_id", table_name="data_analysis_notebook_runs"
    )
    op.drop_index(
        "ix_data_analysis_notebook_runs_notebook_id", table_name="data_analysis_notebook_runs"
    )
    op.drop_table("data_analysis_notebook_runs")

    op.drop_index(
        "ix_notebook_schedules_notebook_enabled",
        table_name="data_analysis_notebook_schedules",
    )
    op.drop_index(
        "ix_data_analysis_notebook_schedules_tenant_id",
        table_name="data_analysis_notebook_schedules",
    )
    op.drop_index(
        "ix_data_analysis_notebook_schedules_project_id",
        table_name="data_analysis_notebook_schedules",
    )
    op.drop_index(
        "ix_data_analysis_notebook_schedules_notebook_id",
        table_name="data_analysis_notebook_schedules",
    )
    op.drop_index(
        "ix_data_analysis_notebook_schedules_next_run_at",
        table_name="data_analysis_notebook_schedules",
    )
    op.drop_index(
        "ix_data_analysis_notebook_schedules_enabled",
        table_name="data_analysis_notebook_schedules",
    )
    op.drop_index(
        "ix_data_analysis_notebook_schedules_archived_at",
        table_name="data_analysis_notebook_schedules",
    )
    op.drop_table("data_analysis_notebook_schedules")
