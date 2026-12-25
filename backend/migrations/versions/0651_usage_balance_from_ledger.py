"""Count open usage from the admission ledger instead of a shared counter row.

Every metered operation used to upsert its scope's ``usage_balances`` row twice
(+1 on admission, -1 on settlement). The deployment-scope
``compute_ms`` row took an upsert from every operation and became a hot row.
Now (``backend/modules/metering/balances.py``):

- ``pending`` and ``active`` are counted from unsettled ``usage_admissions``;
- settlement sets ``in_balance = false`` on the admission row, and a periodic
  fold adds the usage to ``usage_balances.windows`` and sets it back, in one
  transaction;
- ``ix_usage_admission_open`` covers exactly the rows a balance read adds on
  top of the windows (unsettled, or settled and not yet folded).

``in_balance`` has a constant default, stored in the catalog: no table rewrite.
Existing rows are already counted in the windows, so ``true`` is correct for
them. ``usage_balances.pending``/``active`` get a default of 0 so new code can
insert balance rows without naming them while replicas still running the
previous release keep writing them during the rolling deploy. The index is
built CONCURRENTLY and waits out long transactions.

Revision ID: 0651
Revises: 0650
"""

import sqlalchemy as sa
from alembic import op

from backend.migrations.concurrent_indexes import (
    LONG_BUILD_LOCK_TIMEOUT_MS,
    drop_index_concurrently,
    ensure_index_concurrently,
)
from backend.migrations.lock_retry import execute_with_lock_retries

revision = "0651"
down_revision = "0650"
branch_labels = None
depends_on = None

_INDEX = "ix_usage_admission_open"


def upgrade() -> None:
    execute_with_lock_retries(
        op,
        [
            "ALTER TABLE usage_admissions "
            "ADD COLUMN IF NOT EXISTS in_balance BOOLEAN NOT NULL DEFAULT true",
            "ALTER TABLE usage_balances "
            "ALTER COLUMN pending SET DEFAULT 0, ALTER COLUMN active SET DEFAULT 0",
        ],
    )
    ensure_index_concurrently(
        op,
        index_name=_INDEX,
        table_name="usage_admissions",
        columns=["tenant_id", "metric"],
        where=sa.text("actual IS NULL OR NOT in_balance"),
        expected_fragments=("(tenant_id, metric)", "in_balance"),
        build_lock_timeout_ms=LONG_BUILD_LOCK_TIMEOUT_MS,
    )


def downgrade() -> None:
    # The previous release reads settled usage only from the windows and open
    # usage only from the pending/active counters. Refuse while settled rows
    # are unfolded, then rebuild the counters from the unsettled rows.
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM usage_admissions WHERE actual IS NOT NULL AND NOT in_balance)
            THEN
                RAISE EXCEPTION 'usage_admissions has settled rows not yet folded into '
                    'usage_balances; run the usage_balance_fold_1m task before downgrading';
            END IF;
        END $$
        """
    )
    op.execute(
        """
        INSERT INTO usage_balances (scope, metric, payer, pending, active, windows)
        SELECT COALESCE(tenant_id::text, 'deployment'), metric, payer,
               SUM(reserved), COUNT(*), '{}'::jsonb
        FROM usage_admissions WHERE actual IS NULL
        GROUP BY 1, 2, 3
        ON CONFLICT (scope, metric, payer) DO UPDATE
            SET pending = EXCLUDED.pending, active = EXCLUDED.active
        """
    )
    op.execute(
        """
        UPDATE usage_balances b SET pending = 0, active = 0
        WHERE NOT EXISTS (
            SELECT 1 FROM usage_admissions a
            WHERE a.actual IS NULL
              AND COALESCE(a.tenant_id::text, 'deployment') = b.scope
              AND a.metric = b.metric AND a.payer = b.payer
        )
        """
    )
    drop_index_concurrently(op, _INDEX, attempts=5)
    execute_with_lock_retries(
        op,
        [
            "ALTER TABLE usage_balances "
            "ALTER COLUMN pending DROP DEFAULT, ALTER COLUMN active DROP DEFAULT",
            "ALTER TABLE usage_admissions DROP COLUMN IF EXISTS in_balance",
        ],
    )
