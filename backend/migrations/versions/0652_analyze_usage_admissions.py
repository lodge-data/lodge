"""Collect statistics for ``usage_admissions.in_balance`` so the fold uses its index.

0651 added ``in_balance`` and the partial index ``ix_usage_admission_open``. Until
ANALYZE reads the new column, the planner assumes half the table is unfolded:
on a large table the per-minute ``usage_balance_fold_1m`` query chooses
a sequential scan and reads the whole table every minute to find a handful of
rows. With statistics it scans the partial index in milliseconds. Autoanalyze
only fires after 10% of the table changes, so the migration analyzes it once.
Migrations run as the table owner, which ANALYZE requires.

Revision ID: 0652
Revises: 0651
"""

from alembic import op

revision = "0652"
down_revision = "0651"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("ANALYZE usage_admissions")


def downgrade() -> None:
    """Statistics have nothing to undo."""
