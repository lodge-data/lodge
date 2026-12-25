"""Allow audited worker-backed branch reverts.

Revision ID: 0585
Revises: 0584
"""

from alembic import op

revision = "0585"
down_revision = "0584"
branch_labels = None
depends_on = None


def _replace_actions(actions: str) -> None:
    op.drop_constraint("ck_project_branch_merge_run_action", "project_branch_merge_runs")
    op.create_check_constraint(
        "ck_project_branch_merge_run_action", "project_branch_merge_runs", actions
    )


def upgrade() -> None:
    _replace_actions("action IN ('merge','delete','stage','unstage','commit','revert')")


def downgrade() -> None:
    # Refuse when revert audit records exist rather than destroying history.
    _replace_actions("action IN ('merge','delete','stage','unstage','commit')")
