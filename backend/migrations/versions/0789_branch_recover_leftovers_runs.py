"""Allow worker-backed recovery of what a merge left out.

Recovering a merge's leftovers moves and re-points every row of the leftover
changes. On a large merge that outlasts the request, so the browser sees a 504 while
it still succeeds, so it runs as a
branch run, like a large commit. ``recover_leftovers`` is 17 characters, so the
action column widens from 16 to 32; raising a varchar limit is a catalog change
that rewrites nothing.

Revision ID: 0789
Revises: 0788
"""

from alembic import op

from backend.migrations.lock_retry import execute_with_lock_retries

revision = "0789"
down_revision = "0788"
branch_labels = None
depends_on = None

_BOUNDED = "SET LOCAL lock_timeout='250ms'; SET LOCAL statement_timeout='30s'; "
_BEFORE = "'merge','delete','stage','unstage','commit','revert','rebase'"
_AFTER = f"{_BEFORE},'recover_leftovers'"


def _replace_actions(actions: str) -> list[str]:
    return [
        _BOUNDED + "ALTER TABLE project_branch_merge_runs "
        "DROP CONSTRAINT IF EXISTS ck_project_branch_merge_run_action, "
        "ADD CONSTRAINT ck_project_branch_merge_run_action "
        f"CHECK (action IN ({actions})) NOT VALID",
        _BOUNDED + "ALTER TABLE project_branch_merge_runs "
        "VALIDATE CONSTRAINT ck_project_branch_merge_run_action",
    ]


def upgrade() -> None:
    execute_with_lock_retries(
        op,
        [
            _BOUNDED + "ALTER TABLE project_branch_merge_runs ALTER COLUMN action TYPE varchar(32)",
            *_replace_actions(_AFTER),
        ],
    )


def downgrade() -> None:
    # Existing recovery audit rows deliberately fail the validation: the
    # downgrade never erases the record of a recovery. The column stays wide;
    # narrowing it would rewrite the table for nothing.
    execute_with_lock_retries(op, _replace_actions(_BEFORE))
