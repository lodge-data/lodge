"""Say what type each hidden record is, by sheet and rule.

The project page groups hidden records by the sheet that holds them. For
records added or changed in Lodge there is no sheet to name, so the summary
now also counts hidden records by type ("15 people, 4 intake submissions"),
which tells a person what they are confirming without naming records they
may not see.

Revision ID: 0895_access_waiting_record_types
Revises: 0894_access_reattest_rerun
"""

from pathlib import Path

from alembic import op

revision = "0895_access_waiting_record_types"
down_revision = "0894_access_reattest_rerun"
branch_labels = None
depends_on = None

_SQL = Path(__file__).resolve().parent.parent / "sql"


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute((_SQL / "0895_access_waiting_record_types.sql").read_text())


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute((_SQL / "0895_access_waiting_record_types_down.sql").read_text())
