"""Record when each access hold was placed.

A record hold hides a new record, or one whose classified fields changed,
from every reader until the access worker classifies it (migration 0888).
Holds carried no time, so nothing could tell a hold placed a second ago from
one a stalled worker had left for an hour: an administrator who saw
a source table as one they could not open had no way to say how long it had
been hidden.

``created_at`` is when the hold was first placed. A later hold of the same
record by the same rule updates its operations and keeps that time, so the
age covers the whole time the record has been hidden. The scheduler's hold
loop (``backend/workers/access_hold_loop.py``) reads it with the owner role
and exports the age of the oldest hold; no request role can read it.

Revision ID: 0922_access_hold_age
Revises: 0921_json_mapped_properties
"""

from alembic import op

revision = "0922_access_hold_age"
down_revision = "0921_json_mapped_properties"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    # now() is stable, so existing holds take the migration time without a rewrite.
    op.execute(
        "ALTER TABLE lodge_private.access_record_holds "
        "ADD COLUMN created_at timestamptz NOT NULL DEFAULT now()"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE lodge_private.access_record_holds DROP COLUMN created_at")
