"""Journal hosted-app read inputs only where a cached read can observe the change.

Profile freshness columns journal their own facet, which only the entity page
reads; contribution rows and stamp columns no cached read consults are not
journaled. 0909 dropped the freshness columns entirely although the full entity
page shows them.
"""

from pathlib import Path

from alembic import op

revision = "0911_read_input_observed_changes"
down_revision = "0910_mapping_purge_scope"
branch_labels = None
depends_on = None

_SQL = Path(__file__).parents[1] / "sql"


def upgrade() -> None:
    op.execute((_SQL / "0911_read_input_observed_changes.sql").read_text())


def downgrade() -> None:
    op.execute((_SQL / "0909_read_input_bookkeeping.sql").read_text())
    op.execute(
        "DROP FUNCTION IF EXISTS lodge_private.read_input_observed_sql(text, text, text, text)"
    )
    op.execute("DROP FUNCTION IF EXISTS lodge_private.read_input_observation(text)")
