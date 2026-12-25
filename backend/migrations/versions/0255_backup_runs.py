"""Track pg_dump snapshot backup runs.

Revision ID: 0255
Revises: 0254
Create Date: 2026-06-05 15:00:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0255"
down_revision: Union[str, None] = "0254"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "backup_runs",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("filename", sa.String(length=255), nullable=True),
        sa.Column("size_bytes", sa.BigInteger(), nullable=True),
        sa.Column("error_text", sa.Text(), nullable=True),
        sa.Column(
            "actor_user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("source", sa.String(length=16), nullable=False, server_default="manual"),
        sa.CheckConstraint(
            "status IN ('running', 'success', 'failure')",
            name="backup_runs_status_check",
        ),
        sa.CheckConstraint(
            "source IN ('manual', 'scheduled')",
            name="backup_runs_source_check",
        ),
    )
    op.create_index(
        "ix_backup_runs_started_at",
        "backup_runs",
        [sa.text("started_at DESC")],
    )
    op.create_index(
        "ix_backup_runs_running",
        "backup_runs",
        ["status"],
        postgresql_where=sa.text("status = 'running'"),
    )


def downgrade() -> None:
    op.drop_index("ix_backup_runs_running", table_name="backup_runs")
    op.drop_index("ix_backup_runs_started_at", table_name="backup_runs")
    op.drop_table("backup_runs")
