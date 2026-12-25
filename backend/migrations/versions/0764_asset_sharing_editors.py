"""Item sharing names who may edit an item; running a pipeline stops counting as editing it."""

from pathlib import Path

from alembic import op

revision = "0764"
down_revision = "0763"
branch_labels = None
depends_on = None


def upgrade() -> None:
    root = Path(__file__).parents[1] / "sql"
    for name in ("0764_asset_sharing_editors.sql", "0764_pipeline_use_is_not_edit.sql"):
        op.execute((root / name).read_text())


def downgrade() -> None:
    raise RuntimeError("Item editor decisions and their audit evidence must be retained")
