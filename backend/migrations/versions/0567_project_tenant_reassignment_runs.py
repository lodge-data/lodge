"""Add durable project tenant move runs.

Revision ID: 0567
Revises: 0566
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0567"
down_revision: Union[str, None] = "0566"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = "project_tenant_reassignment_runs"


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("project_name", sa.String(length=256), nullable=False),
        sa.Column("source_tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("target_tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("requested_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="queued"),
        sa.Column("stage", sa.String(length=128), nullable=False, server_default="queued"),
        sa.Column(
            "counts",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancel_requested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancel_requested_by", postgresql.UUID(as_uuid=True), nullable=True),
        # RunLeaseMixin: the shared lifecycle's two clocks, its absolute
        # deadline, its broker-offer timing and its counters.
        sa.Column("lease_token", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("progress_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deadline_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("first_claimed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_dispatched_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("dispatch_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("dispatch_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("work_units_done", sa.BigInteger(), nullable=False, server_default=sa.text("0")),
        sa.Column("work_units_total", sa.BigInteger(), nullable=True),
        sa.Column("failure_kind", sa.String(length=32), nullable=True),
        sa.Column("blocked_reason", sa.String(length=200), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["requested_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["cancel_requested_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_project_tenant_move_project", TABLE, ["project_id", "created_at"])
    op.create_index(op.f(f"ix_{TABLE}_created_at"), TABLE, ["created_at"])
    op.create_index(op.f(f"ix_{TABLE}_updated_at"), TABLE, ["updated_at"])
    op.create_index(op.f(f"ix_{TABLE}_tenant_id"), TABLE, ["tenant_id"])
    # Partial, on the active set, for the recovery sweep. Built from the same
    # status literals the vocabulary declares: an active literal missing here
    # is how a sweep stops seeing the runs it exists to reclaim.
    op.create_index(
        f"ix_{TABLE}_run_lease_active",
        TABLE,
        ["lease_expires_at"],
        postgresql_where=sa.text("status IN ('queued', 'running', 'stalled')"),
    )
    op.create_index(
        f"ix_{TABLE}_run_dispatch_active",
        TABLE,
        ["dispatch_expires_at"],
        postgresql_where=sa.text("status IN ('queued')"),
    )


def downgrade() -> None:
    op.drop_table(TABLE)
