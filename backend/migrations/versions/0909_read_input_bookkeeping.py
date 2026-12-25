"""Stop journaling hosted-app read inputs on updates that change only bookkeeping columns.

Tabular projection runs rewrite every profile and contribution of a project with
the same content and a new run id, many times an hour, which made every cached
hosted-app read stale within a minute. The journal now skips an update whose rows
changed nothing outside ``lodge_private.read_input_ignored_columns``. The policy
clock is unchanged.
"""

from pathlib import Path

from alembic import op

revision = "0909_read_input_bookkeeping"
down_revision = "0908_shared_table_read_fence"
branch_labels = None
depends_on = None

_SQL = Path(__file__).parents[1] / "sql"


def _journal_functions_0907() -> str:
    """The two trigger functions exactly as migration 0907 defined them."""

    text = (_SQL / "0907_public_app_read_inputs.sql").read_text()
    start = text.index("CREATE OR REPLACE FUNCTION lodge_private.read_input_changed()")
    end = text.index("-- Whether every named input is journaled")
    return text[start:end]


def upgrade() -> None:
    op.execute((_SQL / "0909_read_input_bookkeeping.sql").read_text())


def downgrade() -> None:
    op.execute(_journal_functions_0907())
    op.execute("DROP FUNCTION IF EXISTS lodge_private.read_input_changed_rows_sql(text, text)")
    op.execute("DROP FUNCTION IF EXISTS lodge_private.read_input_ignored_columns(text)")
