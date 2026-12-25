"""Carry a value released on a merged-away entity to its survivor."""

from pathlib import Path

from alembic import op

revision = "0799"
down_revision = "0798"
branch_labels = None
depends_on = None

_SQL = Path(__file__).parents[1] / "sql"


def upgrade() -> None:
    op.execute((_SQL / "0799_fold_released_member_values.sql").read_text())


def downgrade() -> None:
    original = (_SQL / "0694_access_property_values.sql").read_text()
    start = original.index("CREATE FUNCTION lodge_private.project_property_values(")
    end = original.index("$fn$;\n", start) + len("$fn$;\n")
    op.execute(original[start:end].replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1))
    op.execute(
        "DROP FUNCTION IF EXISTS lodge_private.fold_released_member_values(uuid,uuid,text[])"
    )
