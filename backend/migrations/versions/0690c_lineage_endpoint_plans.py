"""Reuse endpoint query plans without caching access decisions."""

from pathlib import Path

from alembic import op

revision = "0690c"
down_revision = "0690b"
branch_labels = None
depends_on = None


def _install(filename: str) -> None:
    source = Path(__file__).parents[1] / "sql" / filename
    op.execute(source.read_text())


def upgrade() -> None:
    _install("0690c_lineage_endpoint_plans.sql")


def downgrade() -> None:
    _install("0690c_lineage_endpoint_plans_down.sql")
