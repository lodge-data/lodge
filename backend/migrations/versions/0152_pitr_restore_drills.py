"""PITR restore-drill tracking (L03).

Records each PITR restore drill — the rehearsal where an operator
restores a base backup + replays WAL into an isolated database to
prove the archive is sound and the resulting cluster passes
migration-coherence checks. Distinct from
``walg_base_backups`` (L02), which tracks the *production* base
backups that anchor the WAL stream.

The drill itself runs on the operator host (docker + wal-g
orchestration is too deployment-specific to live in Python). This
table is filled by a Lodge CLI subcommand the host script invokes,
so the L04 dashboard can render drill history alongside the WAL-G
backup history.

Revision ID: 0152
Revises: 0151
Create Date: 2026-05-02 06:25:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0152"
down_revision: Union[str, None] = "0151"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "pitr_restore_drills",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        # Recovery PITR target the operator passed to wal-g. Optional —
        # the drill defaults to "latest" when no target is provided.
        sa.Column("target_time", sa.DateTime(timezone=True), nullable=True),
        sa.Column("base_backup_name", sa.String(length=255), nullable=True),
        # The alembic head observed in the *restored* database. Lets
        # an operator catch a drill that succeeded structurally but
        # with a stale revision (e.g. base backup taken before a
        # migration rolled out).
        sa.Column("restored_alembic_revision", sa.String(length=64), nullable=True),
        # Sanity counts collected during verification. nullable when
        # the verify phase didn't reach the relevant table.
        sa.Column("user_count", sa.Integer, nullable=True),
        sa.Column("project_count", sa.Integer, nullable=True),
        sa.Column("document_count", sa.Integer, nullable=True),
        # Truncated to 8 KB by the wrapper for the same reason as
        # walg_base_backups: long stack traces would bloat the row.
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
            name="pitr_restore_drills_status_check",
        ),
        sa.CheckConstraint(
            "source IN ('manual', 'scheduled')",
            name="pitr_restore_drills_source_check",
        ),
    )
    op.create_index(
        "ix_pitr_restore_drills_started_at",
        "pitr_restore_drills",
        [sa.text("started_at DESC")],
    )


def downgrade() -> None:
    op.drop_index("ix_pitr_restore_drills_started_at", table_name="pitr_restore_drills")
    op.drop_table("pitr_restore_drills")
