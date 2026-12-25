"""Object-storage restore-drill tracking (L06).

Records each drill that samples representative document blobs from
the configured object-storage backend and verifies they're
readable. Distinct from L03's ``pitr_restore_drills`` (Postgres
recovery) — this table is the blob-layer equivalent.

Each row captures a sample-size + per-key outcomes summary. The
exhaustive list of failed keys lives in ``failed_keys`` JSONB so
the L04 dashboard can render the specific keys that didn't read
back without paging through audit logs.

Revision ID: 0153
Revises: 0152
Create Date: 2026-05-02 08:45:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0153"
down_revision: Union[str, None] = "0152"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "object_storage_restore_drills",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        # How many keys the drill sampled. NULL while running.
        sa.Column("sample_size", sa.Integer, nullable=True),
        sa.Column("success_count", sa.Integer, nullable=True),
        sa.Column("failure_count", sa.Integer, nullable=True),
        # JSONB list of {"key": "...", "reason": "..."} for the
        # subset that failed. Capped at 100 entries by the wrapper
        # to keep the row bounded; the count fields stay accurate
        # past the cap so operators see "47 failed" even when only
        # the first 100 are listed.
        sa.Column("failed_keys", postgresql.JSONB, nullable=True),
        # Engine-level error captured before per-key sampling could
        # start (e.g. backend factory raised). When set,
        # success/failure counts are 0.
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
            name="object_storage_restore_drills_status_check",
        ),
        sa.CheckConstraint(
            "source IN ('manual', 'scheduled')",
            name="object_storage_restore_drills_source_check",
        ),
    )
    op.create_index(
        "ix_object_storage_restore_drills_started_at",
        "object_storage_restore_drills",
        [sa.text("started_at DESC")],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_object_storage_restore_drills_started_at",
        table_name="object_storage_restore_drills",
    )
    op.drop_table("object_storage_restore_drills")
