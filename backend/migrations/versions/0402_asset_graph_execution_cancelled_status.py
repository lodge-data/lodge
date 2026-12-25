"""Let an asset-graph execution actually be cancelled.

``AssetGraphExecutionStatus`` has declared ``CANCELLED = "cancelled"`` and
``project_branch_tool`` has written it since branch-runtime cancellation
shipped, but the CHECK constraint only ever permitted queued, running,
succeeded, and dead_letter. So the write was rejected by the database and
cancellation could not complete.

The consequence was worse than a failed button. ``runs_settled`` counts a
queued or running asset-graph execution as an active branch runtime, so a
queued execution blocked its branch from committing, and the one operation
that could have cleared it -- cancel -- was the one the constraint refused.
The branch had no exit: it could not settle and it could not be cancelled.

Revision ID: 0402
Revises: 0401
"""

from __future__ import annotations

from alembic import op

revision = "0402"
down_revision = "0401"
branch_labels = None
depends_on = None

_CONSTRAINT = "ck_asset_graph_execution_status"
_TABLE = "asset_graph_executions"
_WITH_CANCELLED = (
    "status IN ('queued','running','succeeded','dead_letter','cancelled')"
)
_WITHOUT_CANCELLED = "status IN ('queued','running','succeeded','dead_letter')"


def upgrade() -> None:
    op.drop_constraint(_CONSTRAINT, _TABLE, type_="check")
    op.create_check_constraint(_CONSTRAINT, _TABLE, _WITH_CANCELLED)


def downgrade() -> None:
    # Rows cancelled while this revision was applied have a status the older
    # constraint forbids, so they are settled to dead_letter -- also terminal,
    # and the closest state the old schema can express.
    op.execute(
        f"UPDATE {_TABLE} SET status = 'dead_letter' WHERE status = 'cancelled'"
    )
    op.drop_constraint(_CONSTRAINT, _TABLE, type_="check")
    op.create_check_constraint(_CONSTRAINT, _TABLE, _WITHOUT_CANCELLED)
