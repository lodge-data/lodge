"""Repair and enforce nonnegative durable-run attempt counters.

Revision ID: 0500
Revises: 0499
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0500"
down_revision = "0499"
branch_labels = None
depends_on = None

TABLES = {
    "tabular_ontology_materialization_runs": "ck_materialization_attempt_nonnegative",
    "tabular_ontology_mapping_purge_runs": "ck_mapping_purge_attempt_nonnegative",
    "project_branch_merge_runs": "ck_branch_run_attempt_nonnegative",
    "ontology_operation_executions": "ck_operation_run_attempt_nonnegative",
}


def upgrade() -> None:
    for table, constraint in TABLES.items():
        op.execute(sa.text(f"UPDATE {table} SET attempt_count = 0 WHERE attempt_count < 0"))
        op.create_check_constraint(
            constraint,
            table,
            "attempt_count >= 0",
        )


def downgrade() -> None:
    for table, constraint in reversed(TABLES.items()):
        op.drop_constraint(constraint, table, type_="check")
