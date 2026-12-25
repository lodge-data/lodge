"""Preserve indexed name search behind the record visibility boundary."""

from pathlib import Path

from alembic import op

revision = "0684"
down_revision = "0683"
branch_labels = None
depends_on = None


def upgrade() -> None:
    source = Path(__file__).parents[1] / "sql" / "0684_entity_search_access.sql"
    op.execute(source.read_text())


def downgrade() -> None:
    op.execute("DROP FUNCTION lodge_entity_search_candidate_ids(uuid, text)")
