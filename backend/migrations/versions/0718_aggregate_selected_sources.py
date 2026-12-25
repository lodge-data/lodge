"""Bind approved aggregates to authenticated rows and selected protected values."""

from pathlib import Path

from alembic import op

revision = "0718"
down_revision = "0717"
branch_labels = None
depends_on = None


def upgrade() -> None:
    source = Path(__file__).parents[1] / "sql" / "0718_aggregate_selected_sources.sql"
    op.execute(source.read_text())


def downgrade() -> None:
    op.execute(
        "DO $$ BEGIN IF EXISTS(SELECT 1 FROM lodge_private.access_aggregate_job_evidence) THEN "
        "RAISE EXCEPTION 'Retained aggregate evidence prevents selected-source downgrade'; "
        "END IF; END $$"
    )
    original = (
        Path(__file__).parents[1] / "sql" / "0712_access_aggregate_releases.sql"
    ).read_text()
    start = original.index("CREATE FUNCTION lodge_private.aggregate_manifest_current")
    end = original.index("CREATE FUNCTION lodge_aggregate_release_current")
    op.execute(original[start:end].replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1))
    op.execute(
        "DROP FUNCTION lodge_private.aggregate_protected_values_snapshot(uuid,text,uuid,text[])"
    )
    op.execute("DROP FUNCTION lodge_private.aggregate_table_row_rule_state(uuid,uuid)")
