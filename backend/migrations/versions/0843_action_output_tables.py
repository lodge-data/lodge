"""Retain action input access on function-produced tables."""

from pathlib import Path

from alembic import op

revision = "0843_action_output_tables"
down_revision = "0842_espn_connector"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        (Path(__file__).resolve().parent.parent / "sql/0843_action_output_tables.sql").read_text()
    )


def downgrade() -> None:
    op.execute("DROP FUNCTION lodge_protect_action_table(text,text)")
    op.execute("DROP FUNCTION lodge_action_table_context(uuid,uuid)")
