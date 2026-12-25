"""Compare alternative options with their match mode made explicit.

Alternative scope options gained ``match`` ("all" by default, or "any"). Rules
saved before it store options without the field, while every rule saved since
stores it, so the widening check would see an unchanged old option as missing
and treat a purely widening edit as stricter. The check now reads a missing
``match`` as "all" on both sides. An option whose match changes still never
counts as unchanged, which keeps the check conservative.
"""

from pathlib import Path

from alembic import op

revision = "0816"
down_revision = "0815"
branch_labels = None
depends_on = None

_SQL = Path(__file__).parents[1] / "sql"


def upgrade() -> None:
    op.execute((_SQL / "0816_access_option_match.sql").read_text())


def downgrade() -> None:
    op.execute(_function("0801_access_widening_changes.sql", "lodge_private.classification_widens"))


def _function(source: str, signature: str) -> str:
    """The ``CREATE FUNCTION`` for ``signature`` in a migration SQL file, replaceable in place."""

    text = (_SQL / source).read_text()
    start = text.index(f"CREATE FUNCTION {signature}")
    end = text.index("$fn$;\n", start) + len("$fn$;\n")
    return text[start:end].replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1)
