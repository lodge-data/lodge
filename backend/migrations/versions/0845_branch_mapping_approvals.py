"""Let an admin approve a branch mapping as a rule input source, on that branch.

Data iterated in a project branch is judged by Main's live rules, so a branch
mapping that writes a rule's inputs needs the same approval Main mappings get.
The approval pins the exact mapping row and admits only its live, leased runs on
the same branch while the branch is active. A merge relabels the mapping onto
Main, which ends the branch approval; Main needs its own approval afterwards.
"""

from pathlib import Path

from alembic import op

revision = "0845_branch_mapping_approvals"
down_revision = "0844_branch_review_access"
branch_labels = None
depends_on = None

_SQL = Path(__file__).resolve().parent.parent / "sql"


def upgrade() -> None:
    op.execute((_SQL / "0845_branch_mapping_approvals.sql").read_text())


def downgrade() -> None:
    op.execute((_SQL / "0845_branch_mapping_approvals_down.sql").read_text())
