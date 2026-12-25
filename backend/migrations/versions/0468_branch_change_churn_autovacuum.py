"""Autovacuum keeps pace with materialization churn on the branch ledgers.

``project_branch_changes`` reached 608MB for ~240k live rows while a 475k-
entity materialization wrote one change row per entity: default autovacuum
thresholds waited for tens of thousands of dead tuples, the visibility map
went stale, and every branch count — the review pane, the agent tool's
inspect, the inline-checks threshold probe — became a 13-second scan.
``entity_tabular_contributions`` takes the same per-run bulk churn (one
COPY'd row per materialized entity per run, stale ones deleted by cleanup).

Same knobs as 0467 gave ``entities``: vacuum at 2% dead tuples, insert
scale 5% so bulk-loaded pages become all-visible promptly (index-only-scan
cost is set by visibility-map freshness), analyze at 2%.
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0468"
down_revision: Union[str, None] = "0467"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_AUTOVACUUM = (
    "autovacuum_vacuum_scale_factor = 0.02, "
    "autovacuum_vacuum_insert_scale_factor = 0.05, "
    "autovacuum_analyze_scale_factor = 0.02"
)
_TABLES = ("project_branch_changes", "entity_tabular_contributions")


def upgrade() -> None:
    for table in _TABLES:
        # SHARE UPDATE EXCLUSIVE only: does not block reads or writes.
        op.execute(f"ALTER TABLE {table} SET ({_AUTOVACUUM})")


def downgrade() -> None:
    for table in _TABLES:
        op.execute(
            f"ALTER TABLE {table} RESET ("
            "autovacuum_vacuum_scale_factor, "
            "autovacuum_vacuum_insert_scale_factor, "
            "autovacuum_analyze_scale_factor)"
        )
