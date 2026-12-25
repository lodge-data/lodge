"""Index the monthly-spend windows that spend enforcement now reads in a loop.

``get_monthly_cost_by_tenant`` and ``get_monthly_cost`` both compute
``SUM(total_cost_usd) WHERE <scope> = ? AND created_at >= <month start>``.
Until now those ran on admin dashboards and one entry check, so a
sequential-ish scan was nobody's problem. The spend gate moves them onto
the pre-execution path: once per LLM credential resolution, and once per
agent-loop iteration for the lifetime of every run.

``token_usage`` had only single-column indexes (``tenant_id``,
``user_id``, ``provider``, ``model_id``, ``total_cost_usd``,
``conversation_id``), so the planner could narrow to the scope but then
had to fetch and date-filter every row that scope had EVER written --
one row per metered LLM call, retained indefinitely by that table's own
docstring. Cost grows with lifetime table size and never comes back down,
which is exactly the wrong shape for a check that now runs per iteration.

These two composites cover the predicate and carry ``total_cost_usd`` so
the sum is answered from the index without touching the heap. Created
CONCURRENTLY: the table is append-only and hot on a live deployment, and
a plain CREATE INDEX takes a lock that blocks the very writes
``record_usage`` performs after every LLM call.

Operator note: a CONCURRENTLY build that fails partway leaves an INVALID
index behind. The planner ignores an invalid index, and the
``IF NOT EXISTS`` here sees the name as taken and skips it, so a retry
would report success while the scan quietly stayed unindexed. If this
revision errors, drop the invalid index before re-running:

    select indexrelid::regclass from pg_index
    where not indisvalid and indrelid = 'token_usage'::regclass;
    DROP INDEX CONCURRENTLY <name>;
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0447"
down_revision: Union[str, None] = "0446"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # CONCURRENTLY cannot run inside a transaction block. autocommit_block is
    # the house mechanism for that (0035, 0039, 0166, 0171); flipping
    # isolation_level on the bound connection instead raises, because Alembic
    # has already opened a transaction on it by the time upgrade() runs.
    with op.get_context().autocommit_block():
        op.execute(
            "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_token_usage_tenant_created "
            "ON token_usage (tenant_id, created_at) INCLUDE (total_cost_usd)"
        )
        op.execute(
            "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_token_usage_user_created "
            "ON token_usage (user_id, created_at) INCLUDE (total_cost_usd)"
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS ix_token_usage_user_created")
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS ix_token_usage_tenant_created")
