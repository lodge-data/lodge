"""Index the access rules a refresh barrier waits on.

The restrictive ``lodge_access_refresh_barrier`` policy hides a project's
records while one of its read classification rules is unapplied, through
``lodge_pending_access_projects()``. That function scanned every row of
``access_rules`` to find the usually
empty pending set, on every call. Policies evaluated inside a per-row function
such as ``lodge_asset_endpoint_visible`` call it once per row, so a lineage
walk over many entity edges spent most of its time in the barrier.

A partial index over exactly the pending predicate stays empty between access
changes, so the barrier reads it in a couple of buffers.
"""

import sqlalchemy as sa
from alembic import op

from backend.migrations.concurrent_indexes import (
    drop_index_concurrently,
    ensure_index_concurrently,
)

revision = "0778"
down_revision = "0777"
branch_labels = None
depends_on = None

_INDEX = "ix_access_rules_pending_classification"


def upgrade() -> None:
    ensure_index_concurrently(
        op,
        index_name=_INDEX,
        table_name="access_rules",
        columns=["project_id"],
        where=sa.text("enabled AND kind = 'classification' AND applied_version <> version"),
        expected_fragments=("(project_id)", "applied_version <> version"),
    )


def downgrade() -> None:
    drop_index_concurrently(op, _INDEX)
