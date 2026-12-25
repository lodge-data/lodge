"""Index bounded-recovery checkpoint pins on materialization runs.

Scratch reclamation keeps a (run, generation) pair while a recovery run pins
it, found by the checkpoint run id inside ``execution_options``. Without an
index that probe reads every run of the mapping and datatable and filters the
JSON, which can be hundreds of runs per pair. The
partial expression index makes it a single lookup and stays small: only runs
that carry a bounded recovery have an entry.

The build is concurrent, so writers to the run table are not blocked, and it
uses the long build wait because materialization transactions on this table
are long.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

from backend.migrations.concurrent_indexes import (
    LONG_BUILD_LOCK_TIMEOUT_MS,
    drop_index_concurrently,
    ensure_index_concurrently,
)
from backend.models.tables.tabular_ontology import RECOVERY_CHECKPOINT_RUN_ID_SQL

revision = "0632"
down_revision = "0631"
branch_labels = None
depends_on = None

_INDEX = "ix_tabular_ontology_runs_recovery_checkpoint"


def upgrade() -> None:
    ensure_index_concurrently(
        op,
        index_name=_INDEX,
        table_name="tabular_ontology_materialization_runs",
        columns=[sa.text(RECOVERY_CHECKPOINT_RUN_ID_SQL)],
        expected_fragments=("bounded_recovery", "checkpoint_run_id", "is not null"),
        where=sa.text(f"{RECOVERY_CHECKPOINT_RUN_ID_SQL} IS NOT NULL"),
        build_lock_timeout_ms=LONG_BUILD_LOCK_TIMEOUT_MS,
    )


def downgrade() -> None:
    drop_index_concurrently(op, _INDEX, attempts=5)
