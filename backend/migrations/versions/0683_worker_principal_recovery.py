"""Restore persisted viewer identities across scheduler and recovery dispatch."""

from pathlib import Path

from alembic import op

revision = "0683"
down_revision = "0682"
branch_labels = None
depends_on = None


def upgrade() -> None:
    source = Path(__file__).parents[1] / "sql" / "0683_worker_principal_recovery.sql"
    op.execute(source.read_text())


def downgrade() -> None:
    op.execute("DROP FUNCTION lodge_worker_principal(text, uuid)")
