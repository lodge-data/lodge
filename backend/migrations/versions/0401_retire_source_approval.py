"""Retire generated-source approval for workflow operations and agent tasks.

Revision ID: 0401
Revises: 0400

Generated Python and generated agent-task prompts were born ``draft`` and could
not run until someone flipped them to ``approved``. That gate predates project
branches: it existed so agent-authored code could not reach live data without a
human in the loop. Project branches made a checked-out branch the isolation boundary, so
the code already cannot touch Main until the branch is merged -- and the merge
is the human in the loop. Keeping the approval step meant reviewing the same
code twice, once to run it at all and again to merge it.

The real safety rails are untouched and still enforce on every run:
``validate_transform_only_operation_source`` (AST policy), the import-root
allowlist, and ``workflow_package_access_requests`` (third-party imports still
require explicit approval). Those check what the code *does*; the status column
only recorded that someone looked at it.

``archived_at`` continues to carry archival on both tables.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0401"
down_revision = "0400"
branch_labels = None
depends_on = None

_TABLES = (
    ("workflow_operations", "ck_workflow_operation_status", "ix_workflow_operations_status"),
    ("workflow_agent_tasks", "ck_workflow_agent_task_status", "ix_workflow_agent_tasks_status"),
)


def upgrade() -> None:
    for table, check_name, index_name in _TABLES:
        # Rows archived via status but never stamped with archived_at would
        # otherwise come back to life when the status column disappears.
        op.execute(
            f"""
            UPDATE {table}
            SET archived_at = COALESCE(archived_at, now())
            WHERE status = 'archived'
            """
        )
        op.drop_constraint(check_name, table, type_="check")
        op.drop_index(index_name, table_name=table)
        op.drop_column(table, "status")
        op.drop_column(table, "approved_by")
        op.drop_column(table, "approved_at")


def downgrade() -> None:
    for table, check_name, index_name in _TABLES:
        op.add_column(
            table,
            sa.Column("status", sa.String(length=32), nullable=False, server_default="draft"),
        )
        op.add_column(table, sa.Column("approved_by", sa.Uuid(), nullable=True))
        op.add_column(
            table,
            sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        )
        # Everything that still exists was runnable, so it comes back approved.
        # Who approved it and when is not recoverable: those columns recorded a
        # step that no longer happened.
        op.execute(
            f"""
            UPDATE {table}
            SET status = CASE WHEN archived_at IS NOT NULL THEN 'archived' ELSE 'approved' END
            """
        )
        op.create_check_constraint(
            check_name,
            table,
            "status IN ('draft','approved','archived')",
        )
        op.create_index(index_name, table, ["tenant_id", "status"])
