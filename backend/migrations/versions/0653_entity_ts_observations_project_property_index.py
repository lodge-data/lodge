"""Index direct time-series observations by project and property name.

A timeline read that finds no data asks whether the property is defined for
the entity's type (``backend/modules/ontology/timeseries/definitions.py``):
an empty series for a defined property, 404 for an unknown name. Direct
observations define a property, so the check needs to find any observation
of a name in a project. The table was indexed only by entity, project and
branch, so an unknown name read every observation in the project. With ``(project_id,
property_name)`` an unknown name is an empty index range and a known name reads only its own
rows.

The index is built CONCURRENTLY and waits out long transactions, then the
table is analyzed so the planner has statistics for it at once (0652).

Revision ID: 0653
Revises: 0652
"""

from alembic import op

from backend.migrations.concurrent_indexes import (
    LONG_BUILD_LOCK_TIMEOUT_MS,
    drop_index_concurrently,
    ensure_index_concurrently,
)

revision = "0653"
down_revision = "0652"
branch_labels = None
depends_on = None

_INDEX = "ix_entity_ts_observations_project_property"


def upgrade() -> None:
    ensure_index_concurrently(
        op,
        index_name=_INDEX,
        table_name="entity_timeseries_observations",
        columns=["project_id", "property_name"],
        expected_fragments=("(project_id, property_name)",),
        build_lock_timeout_ms=LONG_BUILD_LOCK_TIMEOUT_MS,
    )
    with op.get_context().autocommit_block():
        op.execute("ANALYZE entity_timeseries_observations")


def downgrade() -> None:
    drop_index_concurrently(op, _INDEX, attempts=5)
