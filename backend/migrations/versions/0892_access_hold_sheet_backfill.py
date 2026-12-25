"""Re-check the records held before Lodge recorded which sheet holds them.

Migration 0890 started remembering, for each held record, which sheet wrote
the unreviewed input that holds it, so the project page can offer one
"confirm this sheet" step per sheet. Records held before that migration have
no sheet recorded and show only as "being checked", with nothing to confirm,
until something re-checks them. This queues one record refresh for each of
them; the access worker classifies held records first and records their
sheets as it goes.

The downgrade leaves the queued refreshes alone: a refresh re-checks a
record under the rules in force, which is correct at either revision.

Revision ID: 0892_access_hold_sheet_backfill
Revises: 0891_transaction_storage_pins
"""

from pathlib import Path

from alembic import op

revision = "0892_access_hold_sheet_backfill"
down_revision = "0891_transaction_storage_pins"
branch_labels = None
depends_on = None

_SQL = Path(__file__).resolve().parent.parent / "sql"


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute((_SQL / "0892_access_hold_sheet_backfill.sql").read_text())


def downgrade() -> None:
    pass
