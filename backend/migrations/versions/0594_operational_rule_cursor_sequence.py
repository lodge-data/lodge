"""Operational rule dispatch reads a commit-ordered sequence, not a timestamp.

The dispatcher's ``emitted_at`` watermark lost events two ways. A bulk state
entry stamps a whole chunk with one instant; a page bounded at 500 rows could
never step past 720 events sharing that instant, so the cursor re-read the
same page forever and every later event in the project went undispatched. And
an event written early in a long transaction committed behind a watermark a
concurrent sweep had already advanced.

The watermark becomes ``operational_map_events.sequence`` for the project's
Main stream, which is allocated under a per-stream advisory lock and so is
commit-ordered. Existing cursors start 24 hours back, a bounded re-sweep that
dispatches what the timestamp cursor missed; firings key on the event id, so
anything already served is a no-op. The retired timestamp columns stay until
the old release is gone (expand/contract).

Revision ID: 0594
Revises: 0593
"""

import sqlalchemy as sa
from alembic import op

revision = "0594"
down_revision = "0593"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "operational_rule_dispatch_cursors",
        sa.Column("last_sequence", sa.BigInteger(), nullable=True),
    )
    op.execute(
        """
        UPDATE operational_rule_dispatch_cursors AS dispatch_cursor
        SET last_sequence = COALESCE(
            (
                SELECT stream.sequence
                FROM operational_map_events AS stream
                WHERE stream.project_id = dispatch_cursor.project_id
                  AND stream.project_branch_id IS NULL
                  AND stream.recorded_at < now() - interval '24 hours'
                ORDER BY stream.sequence DESC
                LIMIT 1
            ),
            0
        )
        """
    )


def downgrade() -> None:
    op.drop_column("operational_rule_dispatch_cursors", "last_sequence")
