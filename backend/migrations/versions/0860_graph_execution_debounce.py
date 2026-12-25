"""Write-driven graph refresh debounce.

``debounce_started_at`` is when the first write-driven request of the current
queue cycle arrived. Later write-driven requests push ``next_attempt_at`` out
by the debounce window but never past a fixed cap from this instant, so a
stream of writes batches into one rebuild without starving it.

Revision ID: 0860_graph_execution_debounce
Revises: 0859_digest_skip_provenance
"""

from alembic import op

revision = "0860_graph_execution_debounce"
down_revision = "0859_digest_skip_provenance"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # A nullable column is a metadata-only change, but the ACCESS EXCLUSIVE
    # lock must not queue every queue reader behind a long transaction: fail
    # fast and let the deploy retry.
    op.execute("SET LOCAL lock_timeout = '1s'")
    op.execute("SET LOCAL statement_timeout = '10s'")
    op.execute(
        "ALTER TABLE asset_graph_executions "
        "ADD COLUMN IF NOT EXISTS debounce_started_at TIMESTAMP WITH TIME ZONE"
    )


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '1s'")
    op.execute("ALTER TABLE asset_graph_executions DROP COLUMN IF EXISTS debounce_started_at")
