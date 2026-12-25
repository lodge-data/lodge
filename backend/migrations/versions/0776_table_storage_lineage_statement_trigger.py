"""Group a statement's table lineage changes once per table, not once per edge.

``lodge_table_storage_reference`` ran ``table_storage_lineage_group`` for every
inserted, updated or deleted ``asset_edges`` row. Each call resolves the edge's
consumer project with dynamic SQL and walks every storage object of the table,
so a materialization writing many row edges spent most of its time in the
trigger, and folding tens of thousands of duplicate row edges of one table
timed out.

The group function reads only the current state of the table's edges and
references, so calling it once per (table, tenant) after the statement reaches
the same final state as calling it after every row. The consumer project comes
from the statement's lowest-id edge touching that table, the first edge the
per-row trigger would have used to create the group.
"""

from alembic import op

from backend.migrations.lock_retry import execute_with_lock_retries

revision = "0776"
down_revision = "0775"
branch_labels = None
depends_on = None

_GROUP_TOUCHED = """
    FOR touched IN
        SELECT DISTINCT ON (endpoint.table_id, endpoint.tenant_id)
               endpoint.table_id, endpoint.tenant_id, endpoint.edge
        FROM (
            SELECT changed.id, changed.tenant_id, to_jsonb(changed) AS edge,
                   CASE WHEN side.kind = 'upstream' THEN changed.upstream_id
                        ELSE changed.downstream_id END AS table_id
            FROM {source} changed
            CROSS JOIN (VALUES ('upstream'), ('downstream')) side(kind)
            WHERE (side.kind = 'upstream' AND changed.upstream_kind = 'datatable')
               OR (side.kind = 'downstream' AND changed.downstream_kind = 'datatable')
        ) endpoint
        ORDER BY endpoint.table_id, endpoint.tenant_id, endpoint.id
    LOOP
        PERFORM lodge_private.table_storage_lineage_group(
            touched.table_id, touched.tenant_id,
            lodge_private.table_storage_edge_consumer(touched.edge));
    END LOOP;
"""

_STATEMENT_FUNCTION = f"""
CREATE FUNCTION lodge_private.table_storage_lineage_statement() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE touched record;
BEGIN
    IF TG_OP = 'INSERT' THEN
        {_GROUP_TOUCHED.format(source="lodge_storage_new_edges")}
    ELSIF TG_OP = 'DELETE' THEN
        {_GROUP_TOUCHED.format(source="lodge_storage_old_edges")}
    ELSE
        {
    _GROUP_TOUCHED.format(
        source="(SELECT * FROM lodge_storage_new_edges "
        "UNION ALL SELECT * FROM lodge_storage_old_edges)"
    )
}
    END IF;
    RETURN NULL;
END
$fn$
"""

_STATEMENT_TRIGGERS = (
    "CREATE TRIGGER lodge_table_storage_reference_insert AFTER INSERT ON public.asset_edges "
    "REFERENCING NEW TABLE AS lodge_storage_new_edges FOR EACH STATEMENT "
    "EXECUTE FUNCTION lodge_private.table_storage_lineage_statement()",
    "CREATE TRIGGER lodge_table_storage_reference_update AFTER UPDATE ON public.asset_edges "
    "REFERENCING OLD TABLE AS lodge_storage_old_edges NEW TABLE AS lodge_storage_new_edges "
    "FOR EACH STATEMENT EXECUTE FUNCTION lodge_private.table_storage_lineage_statement()",
    "CREATE TRIGGER lodge_table_storage_reference_delete AFTER DELETE ON public.asset_edges "
    "REFERENCING OLD TABLE AS lodge_storage_old_edges FOR EACH STATEMENT "
    "EXECUTE FUNCTION lodge_private.table_storage_lineage_statement()",
)


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '1s'")
    op.execute("SET LOCAL statement_timeout = '10s'")
    op.execute(_STATEMENT_FUNCTION)
    # One step, so writers never see the table without either trigger.
    execute_with_lock_retries(
        op,
        [
            "; ".join(
                ("DROP TRIGGER lodge_table_storage_reference ON public.asset_edges",)
                + _STATEMENT_TRIGGERS
            )
        ],
    )


def downgrade() -> None:
    execute_with_lock_retries(
        op,
        [
            "; ".join(
                tuple(
                    f"DROP TRIGGER lodge_table_storage_reference_{name} ON public.asset_edges"
                    for name in ("insert", "update", "delete")
                )
                + (
                    "CREATE TRIGGER lodge_table_storage_reference AFTER INSERT OR DELETE OR UPDATE "
                    "ON public.asset_edges FOR EACH ROW "
                    "EXECUTE FUNCTION lodge_private.table_storage_lineage_changed()",
                )
            )
        ],
    )
    op.execute("DROP FUNCTION lodge_private.table_storage_lineage_statement()")
