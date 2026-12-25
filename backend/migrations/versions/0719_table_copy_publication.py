"""Publish one exact fresh copied table head under its current actor."""

from pathlib import Path

from alembic import op

from backend.core.ontology.branch_visibility import main_owned_sql
from backend.migrations.table_columns import render_internal_table_columns

revision = "0719"
down_revision = "0718"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute((Path(__file__).parents[1] / "sql" / "0719_object_allocations.sql").read_text())
    op.execute(
        (Path(__file__).parents[1] / "sql" / "0719_stored_row_authentication.sql").read_text()
    )
    op.execute((Path(__file__).parents[1] / "sql" / "0719_table_source_rows.sql").read_text())
    op.execute(
        render_internal_table_columns(
            (Path(__file__).parents[1] / "sql" / "0719_table_copy_publication.sql").read_text()
        )
    )
    branch_source = (Path(__file__).parents[1] / "sql" / "0719_table_branch_copy.sql").read_text()
    placeholder = "%MAIN_OWNED_BRANCH_COPY_SOURCE%"
    if branch_source.count(placeholder) != 2:
        raise RuntimeError("Branch-copy ownership template changed")
    op.execute(
        render_internal_table_columns(
            branch_source.replace(placeholder, main_owned_sql("source", table="data_tables"))
        )
    )


def downgrade() -> None:
    op.execute(
        "DO $$ BEGIN IF EXISTS(SELECT 1 FROM lodge_private.table_storage_objects "
        "WHERE allocation_id IS NOT NULL) "
        "THEN RAISE EXCEPTION 'Durable output ownership prevents downgrade'; END IF; END $$"
    )
    op.execute("DROP FUNCTION lodge_register_object_allocations(text,text,text)")
    op.execute("DROP FUNCTION lodge_settle_object_allocations(text,text)")
    op.execute("DROP FUNCTION lodge_private.object_allocation_owner_active(xid8)")
    op.execute("DROP FUNCTION lodge_attest_table_branch_copy(text,text,text)")
    op.execute("DROP FUNCTION lodge_private.table_copy_system_role()")
    op.execute("DROP INDEX lodge_private.table_storage_allocations")
    op.execute(
        "ALTER TABLE lodge_private.table_storage_objects "
        "DROP COLUMN allocation_id,DROP COLUMN allocation_transaction"
    )
    op.execute(
        "ALTER TABLE lodge_private.table_storage_objects "
        "DROP CONSTRAINT table_storage_objects_storage_kind_check"
    )
    op.execute(
        "ALTER TABLE lodge_private.table_storage_objects "
        "ADD CHECK(storage_kind IN ('parquet','iceberg_catalog'))"
    )
    op.execute("DROP FUNCTION lodge_attest_table_source_rows(text,text,text)")
    op.execute("""
        DO $restore$ DECLARE definition text;
            fragment text:=$s$OR operation IS DISTINCT FROM 'export'$s$; BEGIN
            definition:=pg_get_functiondef('public.lodge_sign_table_destination_rows(text,text,text)'::regprocedure);
            IF position(fragment IN definition)=0 THEN
                RAISE EXCEPTION 'Destination row template changed'; END IF;
            EXECUTE replace(definition,fragment,'OR octet_length(p_rows)>8388608 '||fragment);
        END $restore$;
        """)
    original = render_internal_table_columns(
        (Path(__file__).parents[1] / "sql" / "0717_table_destination_rows.sql").read_text()
    )
    start = original.index("CREATE FUNCTION lodge_private.table_selection_admit")
    end = original.index("CREATE FUNCTION lodge_private.table_selection_floor")
    op.execute(original[start:end].replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1))
    op.execute("DROP TRIGGER zz_lodge_retain_row_authentication ON data_tables")
    op.execute("DROP FUNCTION lodge_private.retain_table_row_authentication()")
    op.execute("ALTER TABLE public.data_tables DROP COLUMN row_authentication_required")
    for relation in (
        "data_tables",
        "data_table_transactions",
        "data_table_files",
        "data_table_branches",
        "data_table_stats",
    ):
        op.execute(f"DROP TRIGGER table_copy_exact_write ON {relation}")
    op.execute("DROP FUNCTION lodge_private.guard_table_copy_write()")
    op.execute("DROP FUNCTION lodge_publish_table_copy(text,text,text)")
    op.execute("DROP FUNCTION lodge_private.publish_table_snapshot(jsonb,text)")
    op.execute(
        "DROP TRIGGER table_branch_publication_complete ON lodge_private.table_copy_publications"
    )
    op.execute("DROP FUNCTION lodge_private.require_complete_branch_publication()")
    op.execute(
        "DROP FUNCTION lodge_private.table_branch_publication_current("
        "lodge_private.table_copy_publications)"
    )
    op.execute("DROP FUNCTION lodge_private.table_copy_write_allowed(uuid,uuid,text,jsonb,jsonb)")
    op.execute("DROP FUNCTION lodge_private.table_copy_expected(text,jsonb)")
    op.execute("DROP TABLE lodge_private.table_copy_publications")
