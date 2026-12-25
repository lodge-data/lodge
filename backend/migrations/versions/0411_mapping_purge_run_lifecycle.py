"""Give mapping purge runs the shared run lifecycle: clocks, deadline, stall.

The purge already had a lease (``lease_token``, ``lease_expires_at``), which
told you a process was alive. It had nothing that told you work was moving, so
a purge grinding through batched deletes and a purge wedged on a lock were the
same row. This adds the second clock and the bounds around it, under the
column names every adopting run table now shares.

This schema step leaves ``deadline_at`` NULL and seeds ``progress_at`` to now
for active rows, granting one full stall window instead of mass-flagging live
work during deployment. Revision 0413 completes the staged rollout by
assigning finite deadlines to legacy active rows.

The status index is rebuilt to include the new ``stalled`` literal. That is
the trap worth naming: a partial index over the active set that does not know
about ``stalled`` silently stops constraining a stalled run.

Revision ID: 0411
Revises: 0410
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

from backend.migrations.concurrent_indexes import (
    drop_index_concurrently,
    ensure_index_concurrently,
)

revision = "0411"
down_revision = "0410"
branch_labels = None
depends_on = None

TABLE = "tabular_ontology_mapping_purge_runs"
ACTIVE_INDEX = "ix_tabular_ontology_mapping_purge_runs_run_lease_active"
ACTIVE_STATUSES = "('queued', 'running', 'stalled')"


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

    # Run age survives every reclaim from here on. ``started_at`` is reset by
    # each claim, so it cannot answer "how long has this been going".
    if lifecycle_was_missing:
        op.execute(
            sa.text(
                f"""
            UPDATE {TABLE}
               SET first_claimed_at = started_at
             WHERE started_at IS NOT NULL
            """
            )
        )
    # One grace window for work that is in flight during the deploy.
    if lifecycle_was_missing:
        op.execute(
            sa.text(
                f"""
            UPDATE {TABLE}
               SET progress_at = now()
             WHERE status IN {ACTIVE_STATUSES}
            """
            )
        )
    # The sweep's own index: partial on the active set, keyed on the liveness
    # clock. The active set stays small, so the remaining predicates filter
    # over it.
    ensure_index_concurrently(
        op,
        index_name=ACTIVE_INDEX,
        table_name=TABLE,
        columns=["lease_expires_at"],
        expected_fragments=("lease_expires_at", "stalled"),
        where=sa.text(f"status IN {ACTIVE_STATUSES}"),
    )


def downgrade() -> None:
    drop_index_concurrently(op, ACTIVE_INDEX)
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
