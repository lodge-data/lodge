"""Allow a bounded wider candidate probe for broad filtered cohorts."""

from pathlib import Path

from alembic import op

revision = "0807"
down_revision = "0806"
branch_labels = None
depends_on = None


def upgrade() -> None:
    source = (
        Path(__file__).parents[1] / "sql" / "0794_indexed_timeseries_candidates.sql"
    ).read_text()
    function = source[
        source.index("CREATE OR REPLACE FUNCTION public.lodge_indexed_timeseries_candidates(") :
    ]
    if function.count("p_limit NOT BETWEEN 1 AND 257") != 1:
        raise RuntimeError("Unexpected frozen candidate function definition")
    op.execute(
        function.replace(
            "lodge_indexed_timeseries_candidates(", "lodge_indexed_timeseries_candidates_wide("
        ).replace("p_limit NOT BETWEEN 1 AND 257", "p_limit NOT BETWEEN 1 AND 25001")
    )


def downgrade() -> None:
    op.execute(
        "DROP FUNCTION IF EXISTS "
        "public.lodge_indexed_timeseries_candidates_wide(uuid,uuid,text,text[],integer)"
    )
