"""Recipient sharing through independent canonical requirements and grant rules."""

from pathlib import Path

from alembic import op

revision = "0707"
down_revision = "0706"
branch_labels = None
depends_on = None


def upgrade() -> None:
    root = Path(__file__).parents[1] / "sql"
    for name in (
        "0707_asset_sharing.sql",
        "0707_asset_sharing_writes.sql",
        "0707_asset_sharing_controls.sql",
    ):
        op.execute((root / name).read_text())


def downgrade() -> None:
    raise RuntimeError("Canonical sharing decisions and their audit evidence must be retained")
