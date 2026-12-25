"""Keep a directly named sharing grant through project-wide grant refreshes."""

from pathlib import Path

from alembic import op

revision = "0769"
down_revision = "0768"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        (Path(__file__).parents[1] / "sql" / "0769_sharing_grants_survive_refresh.sql").read_text()
    )


def downgrade() -> None:
    op.execute(
        (Path(__file__).parents[1] / "sql" / "0693_access_refresh_barriers.sql")
        .read_text()
        .split("-- The policy calls this as an uncorrelated ARRAY subquery")[0]
        .replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1)
        .replace("-- Reads never use grants derived from inputs that have already changed.\n", "")
    )
