"""Refuse shared response bytes while classification is pending or held."""

from pathlib import Path

from alembic import op

revision = "0742"
down_revision = "0741"
branch_labels = None
depends_on = None


def upgrade() -> None:
    source = Path(__file__).parents[1] / "sql" / "0742_pending_access_cache_fence.sql"
    op.execute(source.read_text())


def downgrade() -> None:
    raise RuntimeError("Pending access inputs must continue to fence shared responses")
