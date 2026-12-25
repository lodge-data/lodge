"""Mark tables promoted from Library uploads as uploads.

Promoting a file a person uploaded to the Library stamped its tables with no
producer, which the replace path reads as output of a transform, model or
stream, so a newer export of the same file could not replace the table's
rows. Promotion now stamps ``upload``. This marks the tables it already made
and their branch working copies.

Revision ID: 0931_promoted_tables_are_uploads
Revises: 0930_guest_status_grant_refresh
"""

from pathlib import Path

from alembic import op

revision = "0931_promoted_tables_are_uploads"
down_revision = "0930_guest_status_grant_refresh"
branch_labels = None
depends_on = None

_SQL = Path(__file__).parents[1] / "sql" / "0931_promoted_tables_are_uploads.sql"


def upgrade() -> None:
    op.execute(_SQL.read_text())


def downgrade() -> None:
    # Which tables were unstamped before cannot be told apart from uploads
    # made since, and an upload stamp only widens what may replace a table's
    # rows to a person's newer upload. Downgrading leaves the stamps.
    pass
