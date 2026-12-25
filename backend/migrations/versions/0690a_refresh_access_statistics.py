"""Refresh statistics for metadata-only access columns after security DDL."""

from pathlib import Path

from alembic import op

revision = "0690a"
down_revision = "0690"
branch_labels = None
depends_on = None


def upgrade() -> None:
    source = Path(__file__).parents[1] / "sql" / "0690a_refresh_access_statistics.sql"
    op.execute(source.read_text())


def downgrade() -> None:
    # Planner statistics are valid independently of the migration revision.
    pass
