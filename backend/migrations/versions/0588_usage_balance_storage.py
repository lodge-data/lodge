"""Keep the metering ledgers compact under per-request churn.

``usage_balances`` holds a few dozen rows, but every metered request updates
the deployment-scope ones twice, so the table saw millions of updates and grew
to 56MB of dead versions around its live rows. Each lookup then walked those
versions while holding the rows every request waits on.

- fillfactor 10 spreads the rows so each has room on its own page for HOT
  updates, which PostgreSQL prunes in place without waiting for vacuum.
- Autovacuum runs on a fixed 200-dead-tuple threshold with no cost delay,
  rather than a fraction of a table whose live size never grows.

``usage_admissions`` is written once and settled once per metered operation,
so half its versions die in steady state; the same 2% thresholds that 0467 and
0468 gave the other churned ledgers keep its visibility map current.

All changes are catalog-only (SHARE UPDATE EXCLUSIVE) and block no reads or
writes. Existing dead space is released by the next VACUUM FULL, not here.
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0588"
down_revision: Union[str, None] = "0587"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SETTINGS = {
    "usage_balances": {
        "fillfactor": "10",
        "autovacuum_vacuum_scale_factor": "0",
        "autovacuum_vacuum_threshold": "200",
        "autovacuum_vacuum_cost_delay": "0",
    },
    "usage_admissions": {
        "autovacuum_vacuum_scale_factor": "0.02",
        "autovacuum_vacuum_insert_scale_factor": "0.05",
        "autovacuum_analyze_scale_factor": "0.02",
    },
}


def upgrade() -> None:
    for table, settings in _SETTINGS.items():
        values = ", ".join(f"{key} = {value}" for key, value in settings.items())
        op.execute(f"ALTER TABLE {table} SET ({values})")


def downgrade() -> None:
    for table, settings in _SETTINGS.items():
        op.execute(f"ALTER TABLE {table} RESET ({', '.join(settings)})")
