"""Store each source's access requirement separately and combine them per target."""

from pathlib import Path

from alembic import op
from sqlalchemy import text

revision = "0690"
down_revision = "0689"
branch_labels = None
depends_on = None


def upgrade() -> None:
    source = Path(__file__).parents[1] / "sql" / "0690_access_requirement_contributions.sql"
    op.execute(source.read_text())


def downgrade() -> None:
    op.execute("LOCK TABLE access_tuples IN SHARE MODE")
    if op.get_bind().scalar(text("SELECT EXISTS (SELECT 1 FROM access_tuples)")):
        raise RuntimeError("cannot deactivate access contributions while access tuples exist")
    restore = Path(__file__).parents[1] / "sql" / "0689_history_restore_access.sql"
    op.execute(restore.read_text())
    op.execute("DROP FUNCTION lodge_replace_access_contributions(uuid, text, uuid, jsonb)")
    op.execute("DROP FUNCTION lodge_recompute_access_requirement(uuid, text, uuid)")
    op.execute("DROP FUNCTION lodge_private.logical_access_target(uuid, text, uuid)")
    op.execute("DROP TABLE access_requirement_contributions")
