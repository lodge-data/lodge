"""Durable schedule and claim for the model run and deployment lifecycle lanes.

A run's Azure ML status check re-enqueued itself with a capped backoff, a
deployment waiting for its Container App re-enqueued every 10 seconds without
writing the row, and the scheduler's recovery sweep re-dispatched any active
row whose ``updated_at`` had been quiet for five minutes. A late successor or a
quiet waiting row gained a second message chain, and chains never merged.

Each lane now keeps ``lifecycle_next_at`` (indexed over the statuses the lane
dispatches) and ``lifecycle_claim_token``. Every message carries the row's
token and acts only while it still holds it: an attempt rotates the token to
its one successor, and the sweep only recovers rows whose successor was lost.
Messages still queued in Redis from before this migration carry no token and
are dropped.

The backfill hands every in-flight row to the sweep:

* Active runs (queued, provisioning, running, cancelling) and deployments
  (queued, provisioning, stopping) are scheduled across the next five minutes,
  so the first sweeps do not query Azure for all of them in one burst. Their
  old chains die on delivery, and a row nothing scheduled would still be due.
* A run's ``reconcile_failures`` counted toward no limit before. The new lane
  ends a run after ``model_azure_reconcile_max_failures`` consecutive failures,
  so active runs start that count from zero instead of being failed on their
  first check after the deploy.

Revision ID: 0654
Revises: 0653
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0654"
down_revision = "0653"
branch_labels = None
depends_on = None

_RUN_STATUSES = "'queued','provisioning','running','cancelling'"
_DEPLOYMENT_STATUSES = "'queued','provisioning','stopping'"
#: Partial-index predicates spelled as equalities: row security cannot use an
#: index whose predicate renders as an array comparison, which IN does
#: (see backend.core.db.tenant_policies).
_TABLES = (
    (
        "model_runs",
        "ix_model_runs_lifecycle_due",
        "status = 'queued' OR status = 'provisioning' "
        "OR status = 'running' OR status = 'cancelling'",
    ),
    (
        "model_deployments",
        "ix_model_deployments_lifecycle_due",
        "status = 'queued' OR status = 'provisioning' OR status = 'stopping'",
    ),
)


def upgrade() -> None:
    # Both tables are small, but a blocked ALTER queues every read behind it.
    op.execute("SET LOCAL lock_timeout = '10s'")
    for table, index, predicate in _TABLES:
        op.add_column(
            table, sa.Column("lifecycle_next_at", sa.DateTime(timezone=True), nullable=True)
        )
        op.add_column(
            table, sa.Column("lifecycle_claim_token", sa.String(length=32), nullable=True)
        )
        op.create_index(
            index,
            table,
            ["lifecycle_next_at"],
            postgresql_where=sa.text(predicate),
        )

    backfill_schedule()


def backfill_schedule() -> None:
    """Hand every in-flight row to the claim dispatcher, spread over five minutes."""

    op.execute(
        f"""
        UPDATE model_runs
        SET lifecycle_next_at = now() + random() * interval '5 minutes',
            progress = CASE
                WHEN progress ? 'reconcile_failures'
                THEN progress || '{{"reconcile_failures": 0}}'::jsonb
                ELSE progress
            END
        WHERE status IN ({_RUN_STATUSES})
        """
    )
    op.execute(
        f"""
        UPDATE model_deployments
        SET lifecycle_next_at = now() + random() * interval '5 minutes'
        WHERE status IN ({_DEPLOYMENT_STATUSES})
        """
    )


def downgrade() -> None:
    for table, index, _predicate in _TABLES:
        op.drop_index(index, table_name=table)
        op.drop_column(table, "lifecycle_claim_token")
        op.drop_column(table, "lifecycle_next_at")
