"""Bounded indexed time-series candidates with fail-closed policy parity."""

from pathlib import Path

from alembic import op

revision = "0794"
down_revision = "0793"
branch_labels = None
depends_on = None


def upgrade() -> None:
    source = Path(__file__).parents[1] / "sql" / "0794_indexed_timeseries_candidates.sql"
    op.execute(source.read_text())


def downgrade() -> None:
    op.execute(
        "DROP FUNCTION IF EXISTS "
        "public.lodge_indexed_timeseries_candidates(uuid,uuid,text,text[],integer)"
    )
    op.execute("DROP FUNCTION IF EXISTS lodge_private.indexed_timeseries_policy_valid()")
