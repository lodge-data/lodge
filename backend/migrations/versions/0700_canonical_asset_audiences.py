"""Convert saved asset audiences into ordinary access requirements and grant rules."""

from pathlib import Path

from alembic import op
from sqlalchemy import text

revision = "0700"
down_revision = "0699"
branch_labels = None
depends_on = None


def upgrade() -> None:
    source = Path(__file__).parents[1] / "sql" / "0700_canonical_asset_audiences.sql"
    op.execute(source.read_text())


def downgrade() -> None:
    if op.get_bind().scalar(
        text("SELECT EXISTS(SELECT 1 FROM lodge_private.access_retirement_sources)")
    ):
        raise RuntimeError("Migrated access decisions and their audit evidence must be retained")
    op.execute("DROP TABLE lodge_private.access_retirement_sources")
