"""Allow audited worker-backed selected rebases.

Revision ID: 0586
Revises: 0585
"""

from alembic import op

revision = "0586"
down_revision = "0585"
branch_labels = None
depends_on = None


def _replace_actions(actions: str) -> None:
    op.drop_constraint("ck_project_branch_merge_run_action", "project_branch_merge_runs")
    op.create_check_constraint(
        "ck_project_branch_merge_run_action", "project_branch_merge_runs", actions
    )


def upgrade() -> None:
    _replace_actions("action IN ('merge','delete','stage','unstage','commit','revert','rebase')")


def downgrade() -> None:
    # Existing rebase audit rows deliberately prevent a destructive downgrade.
    _replace_actions("action IN ('merge','delete','stage','unstage','commit','revert')")
