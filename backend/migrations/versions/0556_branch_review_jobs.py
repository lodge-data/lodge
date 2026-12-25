"""Indexed branch inspection and background preparation.

Revision ID: 0556
Revises: 0555
"""

import sqlalchemy as sa
from alembic import op

from backend.migrations.concurrent_indexes import drop_index_concurrently, ensure_index_concurrently

revision = "0556"
down_revision = "0555"
branch_labels = None
depends_on = None


def upgrade():
    op.drop_constraint("ck_project_branch_merge_run_action", "project_branch_merge_runs")
    op.create_check_constraint(
        "ck_project_branch_merge_run_action",
        "project_branch_merge_runs",
        "action IN ('merge','delete','stage','unstage','commit')",
    )
    ensure_index_concurrently(
        op,
        index_name="ix_project_branch_changes_staged",
        table_name="project_branch_changes",
        columns=["branch_id", "id"],
        where=sa.text("staged IS TRUE"),
        expected_fragments=("(branch_id, id)", "staged is true"),
    )
    ensure_index_concurrently(
        op,
        index_name="ix_project_branch_changes_pending",
        table_name="project_branch_changes",
        columns=["branch_id", "staged", "id"],
        where=sa.text("after_fingerprint IS DISTINCT FROM committed_fingerprint"),
        expected_fragments=(
            "(branch_id, staged, id)",
            "(after_fingerprint)::text is distinct from (committed_fingerprint)::text",
        ),
    )


def downgrade():
    drop_index_concurrently(op, "ix_project_branch_changes_pending")
    drop_index_concurrently(op, "ix_project_branch_changes_staged")
    # Do not silently discard preparation-job audit records on downgrade.
    op.drop_constraint("ck_project_branch_merge_run_action", "project_branch_merge_runs")
    op.create_check_constraint(
        "ck_project_branch_merge_run_action",
        "project_branch_merge_runs",
        "action IN ('merge','delete')",
    )
