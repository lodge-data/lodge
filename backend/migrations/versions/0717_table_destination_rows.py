"""Authenticated selected table rows retain their source operation floors."""

from pathlib import Path

from alembic import op

from backend.migrations.table_columns import render_internal_table_columns

revision = "0717"
down_revision = "0716"
branch_labels = None
depends_on = None


def upgrade() -> None:
    source = Path(__file__).parents[1] / "sql" / "0717_table_destination_rows.sql"
    op.execute(render_internal_table_columns(source.read_text()))


def downgrade() -> None:
    op.execute(
        "DO $$ BEGIN IF EXISTS(SELECT 1 FROM lodge_private.table_row_signing_keys) THEN "
        "RAISE EXCEPTION 'Authenticated table rows prevent destination-policy downgrade'; "
        "END IF; END $$"
    )
    op.execute("DROP FUNCTION lodge_inherit_derived_table(uuid,uuid,jsonb)")
    op.execute("DROP FUNCTION lodge_sign_table_destination_rows(text,text,text)")
    op.execute("DROP FUNCTION lodge_table_selection_head(uuid,uuid,text,text[])")
    op.execute("DROP FUNCTION lodge_private.inherit_table_selection(uuid,uuid,uuid,text[])")
    op.execute("DROP FUNCTION lodge_private.table_selection_floor(uuid,uuid,text,text[])")
    op.execute("DROP FUNCTION lodge_private.table_selection_admit(uuid,uuid,text,text[])")
    op.execute("DROP FUNCTION lodge_private.table_selection_snapshot(uuid)")
    op.execute("DROP FUNCTION lodge_private.table_row_data(jsonb)")
    op.execute("DROP FUNCTION lodge_private.table_canonical_json(jsonb)")
    original = (Path(__file__).parents[1] / "sql" / "0713_access_table_row_sources.sql").read_text()
    function = original[original.index("CREATE FUNCTION lodge_table_row_provenance_valid") :]
    op.execute(function.replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1))
