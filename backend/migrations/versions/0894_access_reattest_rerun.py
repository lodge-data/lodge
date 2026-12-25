"""Run again the sheet re-checks an older worker skipped.

Migration 0893 queued a re-check for every confirmed sheet approval, but a
deploy can run migrations while the previous access worker is still
draining. That worker treats a confirmed approval as done and returns at
once, so the re-checks it took attested nothing and the records they should
have released stayed hidden. A re-check by the current worker records
``reattested`` in its result; this queues one again for each confirmed,
current sheet approval that has none, while no other re-check of it is
pending.

The downgrade leaves queued re-checks alone: attesting a confirmed sheet's
records is correct at either revision.

Revision ID: 0894_access_reattest_rerun
Revises: 0893_access_reattest_sheets
"""

from pathlib import Path

from alembic import op

revision = "0894_access_reattest_rerun"
down_revision = "0893_access_reattest_sheets"
branch_labels = None
depends_on = None

_SQL = Path(__file__).resolve().parent.parent / "sql"


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute((_SQL / "0894_access_reattest_rerun.sql").read_text())


def downgrade() -> None:
    pass
