"""Give branch merge/delete runs the shared run lifecycle: clocks, deadline, stall.

A branch run had ``lease_token`` and ``lease_expires_at`` and nothing else, and
the lease only advanced when the work loop called progress back. Branch checks
and the blob scan both run before the first callback, so on a large branch the
lease lapsed during entirely legitimate work and the old sweep dispatched a
second worker onto a live merge. This adds the second clock -- the one that
says whether *work* is moving, as opposed to whether a process is alive -- plus
the bounds around it.

Three things worth naming.

``cancelling`` remains an accepted claimed-status alias during rolling deploys.
Old workers still write it, so removing or rewriting it while they are live
would either reject their write or race it. New workers use the cancellation
flag and stage; a later contract migration may remove the alias after every old
worker is impossible.

``attempt_count`` is seeded to 1 for rows that hold a lease. A branch run ships
with ``max_attempts = 1`` because a merge commits promotion partway through and
re-entering it from the top could promote the same resources twice; an
in-flight row is on its first and only attempt, and if its worker is gone the
sweep fails it with a reason instead of re-running it.

This schema step leaves ``deadline_at`` NULL and seeds ``progress_at`` to now
on active rows, granting one full stall window across the deploy. Revision
0413 completes the staged rollout by assigning finite deadlines to legacy
active rows.

Revision ID: 0412
Revises: 0411
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

from backend.migrations.concurrent_indexes import (
    drop_index_concurrently,
    ensure_index_concurrently,
)

revision = "0412"
down_revision = "0411"
branch_labels = None
depends_on = None

TABLE = "project_branch_merge_runs"
STATUS_CHECK = "ck_project_branch_merge_run_status"
OLD_STATUS_INDEX = "ix_project_branch_merge_runs_status"
ACTIVE_INDEX = "ix_project_branch_merge_runs_run_lease_active"
ACTIVE_STATUSES = "('queued', 'running', 'stalled', 'cancelling')"


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    existing = {column["name"] for column in inspector.get_columns(TABLE)}
    lifecycle_was_missing = "heartbeat_at" not in existing
    additions = (
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("progress_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deadline_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("first_claimed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("work_units_done", sa.BigInteger(), nullable=False, server_default=sa.text("0")),
        sa.Column("work_units_total", sa.BigInteger(), nullable=True),
        sa.Column("failure_kind", sa.String(length=32), nullable=True),
        sa.Column("blocked_reason", sa.String(length=200), nullable=True),
    )
    for column in additions:
        if column.name not in existing:
            op.add_column(TABLE, column)

    # Run age survives every reclaim from here on. ``started_at`` is rewritten
    # by each claim, so it cannot answer "how long has this been going".
    if lifecycle_was_missing:
        op.execute(
            sa.text(
                f"""
            UPDATE {TABLE}
               SET first_claimed_at = started_at,
                   progress_at = now(),
                   attempt_count = CASE WHEN lease_token IS NULL THEN 0 ELSE 1 END
             WHERE status IN {ACTIVE_STATUSES}
            """
            )
        )

    if lifecycle_was_missing:
        op.drop_constraint(STATUS_CHECK, TABLE, type_="check")
        op.create_check_constraint(
            STATUS_CHECK,
            TABLE,
            "status IN "
            "('queued','running','stalled','cancelling','cancelled','succeeded','failed')",
        )

    # The old index covered every status a project had ever finished a run in.
    # Recovery only ever reads the active set, and that set stays tiny.
    ensure_index_concurrently(
        op,
        index_name=ACTIVE_INDEX,
        table_name=TABLE,
        columns=["lease_expires_at"],
        expected_fragments=("lease_expires_at", "stalled", "cancelling"),
        where=sa.text(f"status IN {ACTIVE_STATUSES}"),
    )
    drop_index_concurrently(op, OLD_STATUS_INDEX)


def downgrade() -> None:
    ensure_index_concurrently(
        op,
        index_name=OLD_STATUS_INDEX,
        table_name=TABLE,
        columns=["status", "lease_expires_at"],
        expected_fragments=("status", "lease_expires_at"),
    )
    drop_index_concurrently(op, ACTIVE_INDEX)

    # No row may sit in ``stalled`` when the constraint that permits it goes.
    # ``running`` is what ``stalled`` was: a claimed run, silent rather than
    # dead, whose worker never stopped.
    op.execute(sa.text(f"UPDATE {TABLE} SET status = 'running' WHERE status = 'stalled'"))
    op.drop_constraint(STATUS_CHECK, TABLE, type_="check")
    op.create_check_constraint(
        STATUS_CHECK,
        TABLE,
        "status IN ('queued','running','cancelling','cancelled','succeeded','failed')",
    )

    for column in (
        "blocked_reason",
        "failure_kind",
        "work_units_total",
        "work_units_done",
        "attempt_count",
        "first_claimed_at",
        "deadline_at",
        "progress_at",
        "heartbeat_at",
    ):
        op.drop_column(TABLE, column)
