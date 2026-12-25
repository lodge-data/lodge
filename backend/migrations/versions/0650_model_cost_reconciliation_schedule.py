"""Durable schedule for Azure cost reconciliation of model runs and deployments.

Cost reconciliation used to retry by enqueueing a delayed successor after every
failed query while the scheduler's recovery sweep re-dispatched every
``pending`` or ``error`` row every five minutes. The chains multiplied: 22 runs
that Azure throttled (429) or denied (401) carried 12,000 delayed messages and
448,000 failed attempts. The sweep is now the only dispatcher, and it reads
``cost_next_attempt_at`` through a partial index on ``pending`` rows.

The backfill gives every row the schedule the new code would have written:

* ``pending`` rows that have completed (runs) or stopped (deployments) are due
  one day after that anchor, the initial billing delay. Rows already past it
  are spread across the next hour so they do not hit Azure as one burst.
* ``error`` rows are classified by the error they recorded. An authorization
  denial (401 or 403) cannot succeed on retry: it stays ``error`` with the
  reason recorded. Every other error (throttling, server errors, transport
  failures) was transient, so the row returns to ``pending`` with a fresh
  backoff schedule inside the next hour instead of being stranded.

Revision ID: 0650
Revises: 0649
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0650"
down_revision = "0649"
branch_labels = None
depends_on = None

_TABLES = (
    ("model_runs", "ix_model_runs_cost_due"),
    ("model_deployments", "ix_model_deployments_cost_due"),
)
#: The recorded error text carries the status as ``failed (401): ...``.
_DENIED = r"\((401|403)\)"


def upgrade() -> None:
    # Both tables are small, but a blocked ALTER queues every read behind it.
    op.execute("SET LOCAL lock_timeout = '10s'")
    for table, index in _TABLES:
        op.add_column(
            table, sa.Column("cost_next_attempt_at", sa.DateTime(timezone=True), nullable=True)
        )
        op.create_index(
            index,
            table,
            ["cost_next_attempt_at"],
            postgresql_where=sa.text("cost_reconciliation_status = 'pending'"),
        )

    backfill_schedule()


def backfill_schedule() -> None:
    """Give existing rows the schedule the new code would have written."""

    op.execute(
        """
        UPDATE model_runs
        SET cost_next_attempt_at = GREATEST(
            completed_at + interval '1 day', now() + random() * interval '1 hour'
        )
        WHERE cost_reconciliation_status = 'pending' AND completed_at IS NOT NULL
        """
    )
    op.execute(
        sa.text(
            """
            UPDATE model_runs
            SET provider_state = jsonb_set(
                COALESCE(provider_state, '{}'::jsonb),
                '{cost_reconciliation}',
                COALESCE(provider_state->'cost_reconciliation', '{}'::jsonb)
                || jsonb_build_object(
                    'terminal_reason', 'permanent_rejection',
                    'error_status_code',
                    (substring(provider_state->'cost_reconciliation'->>'error' FROM :denied))::int
                )
            )
            WHERE cost_reconciliation_status = 'error'
              AND provider_state->'cost_reconciliation'->>'error' ~ :denied
            """
        ).bindparams(denied=_DENIED)
    )
    op.execute(
        sa.text(
            """
            UPDATE model_runs
            SET cost_reconciliation_status = 'pending',
                cost_next_attempt_at = now() + random() * interval '1 hour',
                provider_state = jsonb_set(
                    COALESCE(provider_state, '{}'::jsonb),
                    '{cost_reconciliation}',
                    COALESCE(provider_state->'cost_reconciliation', '{}'::jsonb)
                    || '{"consecutive_failures": 0}'::jsonb
                )
            WHERE cost_reconciliation_status = 'error'
              AND completed_at IS NOT NULL
              AND COALESCE(provider_state->'cost_reconciliation'->>'error', '') !~ :denied
            """
        ).bindparams(denied=_DENIED)
    )

    op.execute(
        """
        UPDATE model_deployments
        SET cost_next_attempt_at = GREATEST(
            stopped_at + interval '1 day', now() + random() * interval '1 hour'
        )
        WHERE cost_reconciliation_status = 'pending'
          AND status IN ('stopped', 'failed')
          AND stopped_at IS NOT NULL
        """
    )
    op.execute(
        sa.text(
            """
            UPDATE model_deployments
            SET progress = progress || jsonb_build_object(
                'cost_reconciliation',
                jsonb_build_object(
                    'error', progress->>'cost_reconciliation_error',
                    'error_status_code',
                    (substring(progress->>'cost_reconciliation_error' FROM :denied))::int,
                    'terminal_reason', 'permanent_rejection'
                )
            )
            WHERE cost_reconciliation_status = 'error'
              AND progress->>'cost_reconciliation_error' ~ :denied
            """
        ).bindparams(denied=_DENIED)
    )
    op.execute(
        sa.text(
            """
            UPDATE model_deployments
            SET cost_reconciliation_status = 'pending',
                cost_next_attempt_at = now() + random() * interval '1 hour',
                progress = progress || jsonb_build_object(
                    'cost_reconciliation',
                    jsonb_build_object(
                        'error', progress->>'cost_reconciliation_error',
                        'consecutive_failures', 0
                    )
                )
            WHERE cost_reconciliation_status = 'error'
              AND stopped_at IS NOT NULL
              AND COALESCE(progress->>'cost_reconciliation_error', '') !~ :denied
            """
        ).bindparams(denied=_DENIED)
    )


def downgrade() -> None:
    for table, index in _TABLES:
        op.drop_index(index, table_name=table)
        op.drop_column(table, "cost_next_attempt_at")
