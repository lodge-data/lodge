"""Attest the earlier syncs of sheets confirmed before Lodge attested whole sheets.

A sheet confirmation used to attest only the records of the one sync it
named. Lodge now attests every record the sheet wrote, but confirmations
completed before that change were never run again, so records from the
sheet's earlier syncs stayed hidden while the sheet showed as confirmed.
This queues one re-check for each confirmed sheet approval of an enabled
rule's current version. The access worker attests the records it missed,
leaves the approval complete as it was, and skips any approval no longer
current.

The downgrade leaves queued re-checks alone: attesting a confirmed sheet's
records is correct at either revision.

Revision ID: 0893_access_reattest_sheets
Revises: 0892_access_hold_sheet_backfill
"""

from pathlib import Path

from alembic import op

revision = "0893_access_reattest_sheets"
down_revision = "0892_access_hold_sheet_backfill"
branch_labels = None
depends_on = None

_SQL = Path(__file__).resolve().parent.parent / "sql"


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute((_SQL / "0893_access_reattest_sheets.sql").read_text())


def downgrade() -> None:
    pass
