"""Let a branch review skip per-record checks only for a fully cleared caller.

Every project role can review a branch, and the review names the records each
change touches. The review judges each change by the caller's record access;
``lodge_project_operation_cleared`` is the one probe that lets a caller who may
see every record of the project for an operation skip that per-record check.
"""

from pathlib import Path

from alembic import op

revision = "0844_branch_review_access"
down_revision = "0843_action_output_tables"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        (Path(__file__).resolve().parent.parent / "sql/0844_branch_review_access.sql").read_text()
    )


def downgrade() -> None:
    op.execute("DROP FUNCTION public.lodge_project_operation_cleared(uuid, text)")
