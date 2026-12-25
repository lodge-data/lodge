"""Bind serving worker authority to exact immutable authenticated admissions."""

from pathlib import Path

from alembic import op

revision = "0744"
down_revision = "0743"
branch_labels = None
depends_on = None


def upgrade() -> None:
    source = Path(__file__).parents[1] / "sql" / "0744_model_serving_intents.sql"
    op.execute(source.read_text())


def downgrade() -> None:
    raise RuntimeError("Original serving admission evidence cannot be discarded")
