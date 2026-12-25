"""Index superseded graph refreshes by the run that superseded them.

Property index work cleanup walks supersession links recursively from every
run whose property index completed. Each step joined the run table on
``execution_options -> 'graph_refresh_after_property_index' ->> 'superseded_by'``
with no index, so it filtered every run of the mapping and project for every
run in the walk. With many starting runs and many runs per mapping the
statement could outlast the scheduler's tick. Only superseded runs carry the link, so the partial
index holds a handful of rows and makes each step a lookup.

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
from backend.models.tables.tabular_ontology import (
    GRAPH_REFRESH_SUPERSEDED_BY_SQL,
    GRAPH_REFRESH_SUPERSEDED_SQL,
)

revision = "0633"
down_revision = "0632"
branch_labels = None
depends_on = None

_INDEX = "ix_tabular_ontology_runs_graph_refresh_superseded_by"


def upgrade() -> None:
    ensure_index_concurrently(
        op,
        index_name=_INDEX,
        table_name="tabular_ontology_materialization_runs",
        columns=[sa.text(GRAPH_REFRESH_SUPERSEDED_BY_SQL)],
        expected_fragments=("graph_refresh_after_property_index", "superseded_by", "superseded'"),
        where=sa.text(GRAPH_REFRESH_SUPERSEDED_SQL),
        build_lock_timeout_ms=LONG_BUILD_LOCK_TIMEOUT_MS,
    )


def downgrade() -> None:
    drop_index_concurrently(op, _INDEX, attempts=5)
