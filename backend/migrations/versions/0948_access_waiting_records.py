"""Name the records a sheet holds back, for the person who may confirm it.

The project page said how many records a sheet hides and of what type, which
is not enough to decide whether to trust the change. Held records read as
"not found" to everyone, so ``lodge_access_waiting_records`` names them. The
API shows them only to someone who may confirm every rule holding them.

Revision ID: 0948_access_waiting_records
Revises: 0947_outbox_verdict_fk_indexes
"""

from pathlib import Path

from alembic import op

revision = "0948_access_waiting_records"
down_revision = "0947_outbox_verdict_fk_indexes"
branch_labels = None
depends_on = None

_SQL = Path(__file__).resolve().parent.parent / "sql"


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute((_SQL / "0948_access_waiting_records.sql").read_text())


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute((_SQL / "0948_access_waiting_records_down.sql").read_text())
