"""Restart model input warm-ups under evidence algorithm 2 (reviewed runs, unmatched scans)."""

from alembic import op

revision = "0766"
down_revision = "0765"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Algorithm 1 rows are unreachable under the new digest but would still mark
    # their runs fresh. Attempts suppress a retry until an input changes, and every
    # attempt so far ran without the run's migration review.
    op.execute("DELETE FROM lodge_private.model_input_evidence")
    op.execute("DELETE FROM lodge_private.model_input_evidence_attempts")


def downgrade() -> None:
    # Both tables are a recomputable cache and its retry throttle: nothing to restore.
    pass
