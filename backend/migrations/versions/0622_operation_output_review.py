"""Hold an agent's reported output for review before its effects apply.

An ``agent_task`` operation whose type sets
``approval_policy.review_agent_output`` stops after its agent reports: the
reported values wait on the run in the new ``pending_output_review`` status
until a reviewer approves (effects apply), rejects (nothing is written), or
requests a revision. This revision:

1. widens ``ck_ontology_operation_run_status`` to allow
   ``pending_output_review``. Existing rows already satisfy the wider set, so
   the constraint is added ``NOT VALID`` and validated in its own step, which
   only takes a SHARE UPDATE EXCLUSIVE lock;
2. adds ``output_reviewed_by`` (who approved or rejected the output) and
   ``output_reviewed_at``, both nullable with no default (catalog-only), and
   the ``users`` foreign key, added ``NOT VALID`` and then validated;
3. indexes ``output_reviewed_by`` concurrently for the ``ON DELETE SET NULL``
   key, first dropping an INVALID leftover from an interrupted attempt.

Rollout: the agent worker must run this release before any operation type
enables ``review_agent_output``. An older worker ignores the key and applies
the agent's output at once.

Each step is its own short, idempotent transaction (``execute_with_lock_retries``).
The downgrade cancels any run still held for output review, since the narrower
constraint cannot hold it, then restores the previous constraint.

Revision ID: 0622
Revises: 0621
"""

from __future__ import annotations

from alembic import op

from backend.migrations.lock_retry import execute_with_lock_retries

revision = "0622"
down_revision = "0621"
branch_labels = None
depends_on = None

_TABLE = "ontology_operation_runs"
_STATUS_CHECK = "ck_ontology_operation_run_status"
_FK = "ontology_operation_runs_output_reviewed_by_fkey"
_INDEX = "ix_ontology_operation_runs_output_reviewed_by"

_NEW_STATUSES = (
    "draft",
    "pending_approval",
    "approved",
    "executing",
    "pending_output_review",
    "succeeded",
    "failed",
    "cancelled",
)
_OLD_STATUSES = tuple(status for status in _NEW_STATUSES if status != "pending_output_review")


def _status_check(statuses: tuple[str, ...]) -> str:
    joined = ",".join(f"'{status}'" for status in statuses)
    return (
        f"ALTER TABLE {_TABLE} DROP CONSTRAINT IF EXISTS {_STATUS_CHECK};\n"
        f"ALTER TABLE {_TABLE} ADD CONSTRAINT {_STATUS_CHECK} "
        f"CHECK (status IN ({joined})) NOT VALID"
    )


def upgrade() -> None:
    execute_with_lock_retries(
        op,
        [
            _status_check(_NEW_STATUSES),
            f"ALTER TABLE {_TABLE} VALIDATE CONSTRAINT {_STATUS_CHECK}",
            f"ALTER TABLE {_TABLE} ADD COLUMN IF NOT EXISTS output_reviewed_by uuid, "
            "ADD COLUMN IF NOT EXISTS output_reviewed_at timestamptz",
            "DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_constraint "
            f"WHERE conname = '{_FK}') THEN "
            f"ALTER TABLE {_TABLE} ADD CONSTRAINT {_FK} FOREIGN KEY (output_reviewed_by) "
            "REFERENCES users(id) ON DELETE SET NULL NOT VALID; END IF; END $$",
            f"ALTER TABLE {_TABLE} VALIDATE CONSTRAINT {_FK}",
            # A CREATE INDEX CONCURRENTLY interrupted on an earlier attempt
            # leaves an INVALID index behind, which IF NOT EXISTS would then
            # accept as done. Drop only that leftover; a valid one stays.
            "DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_index i "
            "JOIN pg_class c ON c.oid = i.indexrelid "
            f"WHERE c.relname = '{_INDEX}' AND NOT i.indisvalid) THEN "
            f"EXECUTE 'DROP INDEX {_INDEX}'; END IF; END $$",
            f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {_INDEX} ON {_TABLE} (output_reviewed_by)",
        ],
    )


def downgrade() -> None:
    execute_with_lock_retries(
        op,
        [
            f"DROP INDEX CONCURRENTLY IF EXISTS {_INDEX}",
            f"ALTER TABLE {_TABLE} DROP CONSTRAINT IF EXISTS {_FK}, "
            "DROP COLUMN IF EXISTS output_reviewed_at, DROP COLUMN IF EXISTS output_reviewed_by",
            f"UPDATE {_TABLE} SET status = 'cancelled' WHERE status = 'pending_output_review'",
            _status_check(_OLD_STATUSES),
            f"ALTER TABLE {_TABLE} VALIDATE CONSTRAINT {_STATUS_CHECK}",
        ],
    )
