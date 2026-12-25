"""Exact raw-table source reviews on the existing governance queue."""

from pathlib import Path

from alembic import op
from sqlalchemy import text

revision = "0714"
down_revision = "0713"
branch_labels = None
depends_on = None


def upgrade() -> None:
    source = Path(__file__).parents[1] / "sql" / "0714_access_table_row_reviews.sql"
    op.execute(source.read_text())


def downgrade() -> None:
    if op.get_bind().scalar(text("SELECT EXISTS(SELECT 1 FROM lodge_private.table_row_reviews)")):
        raise RuntimeError("Raw table review evidence must be retained")
    op.execute("DROP FUNCTION lodge_request_table_row_review(uuid,uuid,uuid,uuid,integer)")
    op.execute("DROP FUNCTION lodge_private.table_row_source_snapshot(uuid)")
    op.execute("DROP TABLE lodge_private.table_row_reviews")
