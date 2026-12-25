"""Completed cards remember what they were built from, so only a change rebuilds them.

``inputs_fence`` is the project's data version (plus the inputs the version log
cannot see) when the card was built; ``changes_at`` is the earliest instant one
of the card's time windows turns over. ``refresh_cutoff`` belonged to the
hourly cycle; it becomes nullable so the release still running during cutover
keeps writing it, and a later release drops it.
"""

from alembic import op

revision = "0771"
down_revision = "0770"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '1s'")
    op.execute("SET LOCAL statement_timeout = '10s'")
    op.execute("ALTER TABLE entity_brief_snapshots ADD COLUMN inputs_fence TEXT")
    op.execute("ALTER TABLE entity_brief_snapshots ADD COLUMN changes_at TIMESTAMP WITH TIME ZONE")
    op.execute("ALTER TABLE entity_brief_snapshots ALTER COLUMN refresh_cutoff DROP NOT NULL")


def downgrade() -> None:
    op.execute(
        "UPDATE entity_brief_snapshots SET refresh_cutoff = as_of WHERE refresh_cutoff IS NULL"
    )
    op.execute("ALTER TABLE entity_brief_snapshots ALTER COLUMN refresh_cutoff SET NOT NULL")
    op.execute("ALTER TABLE entity_brief_snapshots DROP COLUMN changes_at")
    op.execute("ALTER TABLE entity_brief_snapshots DROP COLUMN inputs_fence")
