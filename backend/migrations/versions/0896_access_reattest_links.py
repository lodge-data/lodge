"""Re-check confirmed sheets so they vouch for the relationships they wrote.

A sheet confirmation vouched only for rows naming the sheet in
``source_mapping_id``. Relationship rows have no such column, so the plain
links a sheet's join writes were never vouched for, and grant rules that
follow them lost admission whenever a confirmation went stale. The worker now
finds those links through the sheet's join contributions. This queues one
re-check for each confirmed, current sheet approval of an enabled rule that
reads relationships, so existing confirmations cover the links without
anyone confirming again.

It ships after the worker that finds the links is live. An older worker
draining during the deploy would take these re-checks and scan no links.

The downgrade leaves queued re-checks alone: vouching for a confirmed
sheet's own links is correct at either revision.

Revision ID: 0896_access_reattest_links
Revises: 0895_access_waiting_record_types
"""

from pathlib import Path

from alembic import op

revision = "0896_access_reattest_links"
down_revision = "0895_access_waiting_record_types"
branch_labels = None
depends_on = None

_SQL = Path(__file__).resolve().parent.parent / "sql"


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute((_SQL / "0896_access_reattest_links.sql").read_text())


def downgrade() -> None:
    pass
