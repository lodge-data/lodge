"""Preserve indexed property filters under record policies."""

from pathlib import Path

from alembic import op

revision = "0685"
down_revision = "0684"
branch_labels = None
depends_on = None


def upgrade() -> None:
    source = Path(__file__).parents[1] / "sql" / "0685_property_search_access.sql"
    op.execute(source.read_text())


def downgrade() -> None:
    op.execute(
        "DROP FUNCTION lodge_property_value_candidate_ids("
        "uuid, text, text, text, jsonb, text, uuid[])"
    )
