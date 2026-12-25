"""Private row governance signing keys and durable rule-to-table ownership."""

from pathlib import Path

from alembic import op
from sqlalchemy import text

revision = "0713"
down_revision = "0712"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        (Path(__file__).parents[1] / "sql" / "0713_access_table_row_sources.sql").read_text()
    )


def downgrade() -> None:
    if op.get_bind().scalar(
        text("SELECT EXISTS (SELECT 1 FROM lodge_private.table_row_rule_targets)")
    ):
        raise RuntimeError("Applied table row rule ownership must be retained")
    op.execute("DROP FUNCTION lodge_table_row_provenance_valid(uuid,uuid,jsonb)")
    op.execute(
        "DROP TABLE lodge_private.table_row_rule_targets, lodge_private.table_row_signing_keys"
    )
