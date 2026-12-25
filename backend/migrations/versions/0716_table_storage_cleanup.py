"""Reference-safe table cleanup on the shared governance worker queue."""

from pathlib import Path

from alembic import op

revision = "0716"
down_revision = "0715"
branch_labels = None
depends_on = None


def upgrade() -> None:
    source = Path(__file__).parents[1] / "sql" / "0716_table_storage_cleanup.sql"
    op.execute(source.read_text())


def downgrade() -> None:
    raise RuntimeError("Table storage cleanup evidence and tombstones must be retained")
