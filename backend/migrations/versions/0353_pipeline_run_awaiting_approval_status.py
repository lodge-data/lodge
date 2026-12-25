"""Allow the ``awaiting_approval`` managed-pipeline run/run-node status.

Revision ID: 0353
Revises: 0352

A run pauses at a mid-chain approval gate as ``awaiting_approval`` (non-terminal,
resumable) and its gate node parks in the same status. Both the run and run-node
status columns carry a CHECK constraint enumerating the allowed values, so the
new status has to be added to each before a write can persist it.
"""

from __future__ import annotations

from alembic import op

revision = "0353"
down_revision = "0352"
branch_labels = None
depends_on = None

_RUN_CONSTRAINT = "ck_managed_pipeline_run_status"
_RUN_TABLE = "managed_pipeline_runs"
_NODE_CONSTRAINT = "ck_managed_pipeline_run_node_status"
_NODE_TABLE = "managed_pipeline_run_nodes"

_NEW_STATUSES = (
    "pending",
    "running",
    "awaiting_approval",
    "succeeded",
    "failed",
    "blocked",
    "cancelled",
    "skipped",
)
_OLD_STATUSES = (
    "pending",
    "running",
    "succeeded",
    "failed",
    "blocked",
    "cancelled",
    "skipped",
)


def _status_in(statuses: tuple[str, ...]) -> str:
    joined = ",".join(f"'{status}'" for status in statuses)
    return f"status IN ({joined})"


def upgrade() -> None:
    op.drop_constraint(_RUN_CONSTRAINT, _RUN_TABLE, type_="check")
    op.create_check_constraint(_RUN_CONSTRAINT, _RUN_TABLE, _status_in(_NEW_STATUSES))
    op.drop_constraint(_NODE_CONSTRAINT, _NODE_TABLE, type_="check")
    op.create_check_constraint(_NODE_CONSTRAINT, _NODE_TABLE, _status_in(_NEW_STATUSES))


def downgrade() -> None:
    op.drop_constraint(_NODE_CONSTRAINT, _NODE_TABLE, type_="check")
    op.create_check_constraint(_NODE_CONSTRAINT, _NODE_TABLE, _status_in(_OLD_STATUSES))
    op.drop_constraint(_RUN_CONSTRAINT, _RUN_TABLE, type_="check")
    op.create_check_constraint(_RUN_CONSTRAINT, _RUN_TABLE, _status_in(_OLD_STATUSES))
