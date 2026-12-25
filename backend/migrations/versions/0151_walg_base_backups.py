"""WAL-G base-backup tracking (L02).

Records every WAL-G base-backup attempt that runs through Lodge so the
admin DR dashboard (L04) can show base-backup history without
re-querying the WAL-G archive (which would require S3 credentials at
read time and a wal-g binary roundtrip).

Continuous WAL push is configured at the Postgres level via
``archive_command`` and is observed via L01's
``/api/admin/dr/readiness`` endpoint. This table is specifically for
the *base-backup* runs that anchor the WAL stream — those are
operator-triggered (or scheduler-triggered) and we need a durable
log of when they ran, whether they succeeded, and how big they were.

Revision ID: 0151
Revises: 0150
Create Date: 2026-05-02 05:30:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0151"
down_revision: Union[str, None] = "0150"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "walg_base_backups",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "status",
            sa.String(length=16),
            nullable=False,
        ),
        # Free-form WAL-G backup name (e.g. "base_000000010000000000000003").
        # Recorded only on success; null while running and on failure
        # before WAL-G assigned a name.
        sa.Column("backup_name", sa.String(length=255), nullable=True),
        sa.Column("size_bytes", sa.BigInteger, nullable=True),
        # Truncated at 8KB to keep an obscenely long stack trace from
        # bloating the row. Full output goes to the api container logs.
        sa.Column("error_text", sa.Text, nullable=True),
        sa.Column(
            "actor_user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "source",
            sa.String(length=16),
            nullable=False,
            server_default="manual",
        ),
        sa.CheckConstraint(
            "status IN ('running', 'success', 'failure')",
            name="walg_base_backups_status_check",
        ),
        sa.CheckConstraint(
            "source IN ('manual', 'scheduled')",
            name="walg_base_backups_source_check",
        ),
    )
    # Most queries are "show me recent base backups, newest first" —
    # an index on started_at DESC keeps that scan cheap once the table
    # has years of history.
    op.create_index(
        "ix_walg_base_backups_started_at",
        "walg_base_backups",
        [sa.text("started_at DESC")],
    )
    # Partial index for the "is anything currently running?" query
    # the trigger endpoint runs to refuse concurrent base-backups.
    op.create_index(
        "ix_walg_base_backups_running",
        "walg_base_backups",
        ["status"],
        postgresql_where=sa.text("status = 'running'"),
    )


def downgrade() -> None:
    op.drop_index("ix_walg_base_backups_running", table_name="walg_base_backups")
    op.drop_index("ix_walg_base_backups_started_at", table_name="walg_base_backups")
    op.drop_table("walg_base_backups")
