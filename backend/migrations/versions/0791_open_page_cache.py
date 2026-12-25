"""Fence shared projected entity pages when their own inputs are open."""

from pathlib import Path

from alembic import op

revision = "0791"
down_revision = "0790"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute((Path(__file__).parents[1] / "sql" / "0791_open_page_cache.sql").read_text())


def downgrade() -> None:
    op.execute("DROP FUNCTION public.lodge_open_entity_page_fence(uuid)")
