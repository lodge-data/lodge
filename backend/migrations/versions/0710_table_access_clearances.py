"""Let a reader ask for its clearances and whether a table copy would be complete."""

from pathlib import Path

from alembic import op

revision = "0710"
down_revision = "0708"
branch_labels = None
depends_on = None


def upgrade() -> None:
    source = Path(__file__).parents[1] / "sql" / "0710_table_access_clearances.sql"
    op.execute(source.read_text())


def downgrade() -> None:
    op.execute("DROP FUNCTION lodge_project_copy_complete(uuid)")
    op.execute("DROP FUNCTION lodge_principal_cleared_markings(uuid)")
