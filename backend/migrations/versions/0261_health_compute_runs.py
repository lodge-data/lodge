"""add durable health compute runs

Revision ID: 0261
Revises: 0260
Create Date: 2026-06-05 18:30:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0261"
down_revision = "0260"
branch_labels = None
depends_on = None

_STATUS_CHECK = "status IN ('queued', 'planning', 'running', 'success', 'failure', 'cancelled')"


def upgrade() -> None:
    op.create_table(
        "health_compute_runs",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("requested_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("started_at", sa.DateTime(), nullable=True),
        sa.Column("finished_at", sa.DateTime(), nullable=True),
        sa.Column("total_batches", sa.Integer(), nullable=False),
        sa.Column("queued_batches", sa.Integer(), nullable=False),
        sa.Column("running_batches", sa.Integer(), nullable=False),
        sa.Column("succeeded_batches", sa.Integer(), nullable=False),
        sa.Column("failed_batches", sa.Integer(), nullable=False),
        sa.Column("total_assets", sa.Integer(), nullable=False),
        sa.Column("processed_assets", sa.Integer(), nullable=False),
        sa.Column("failed_assets", sa.Integer(), nullable=False),
        sa.Column("progress_message", sa.Text(), nullable=True),
        sa.Column("error_text", sa.Text(), nullable=True),
        sa.CheckConstraint(_STATUS_CHECK, name="health_compute_runs_status_check"),
        sa.ForeignKeyConstraint(["requested_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_health_compute_runs_status_created",
        "health_compute_runs",
        ["status", "created_at"],
    )

    op.create_table(
        "health_compute_batches",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("batch_index", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("asset_refs", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("total_assets", sa.Integer(), nullable=False),
        sa.Column("processed_assets", sa.Integer(), nullable=False),
        sa.Column("failed_assets", sa.Integer(), nullable=False),
        sa.Column("started_at", sa.DateTime(), nullable=True),
        sa.Column("finished_at", sa.DateTime(), nullable=True),
        sa.Column("error_text", sa.Text(), nullable=True),
        sa.CheckConstraint(_STATUS_CHECK, name="health_compute_batches_status_check"),
        sa.ForeignKeyConstraint(["run_id"], ["health_compute_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_health_compute_batches_run_id", "health_compute_batches", ["run_id"])
    op.create_index(
        "ix_health_compute_batches_run_status",
        "health_compute_batches",
        ["run_id", "status", "batch_index"],
    )


def downgrade() -> None:
    op.drop_index("ix_health_compute_batches_run_status", table_name="health_compute_batches")
    op.drop_index("ix_health_compute_batches_run_id", table_name="health_compute_batches")
    op.drop_table("health_compute_batches")
    op.drop_index("ix_health_compute_runs_status_created", table_name="health_compute_runs")
    op.drop_table("health_compute_runs")
