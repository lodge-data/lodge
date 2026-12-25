"""Capture and enforce current and historical snapshot requirements."""

import logging
from pathlib import Path

from alembic import op
from sqlalchemy import text

from backend.migrations.lock_retry import execute_with_lock_retries, trigger_steps

revision = "0689"
down_revision = "0688"
branch_labels = None
depends_on = None

_ASSETS = {
    "entity": "entities",
    "relationship": "entity_relationships",
    "connector": "connector_configs",
    "datatable": "data_tables",
    "model": "model_assets",
    "document": "documents",
    "web_corpus": "web_corpora",
    "file": "files",
    "video": "videos",
    "tabular_ontology_mapping": "tabular_ontology_mappings",
    "network_graph_projection": "network_graph_projections",
    "document_workspace": "document_workspaces",
    "video_workspace": "video_workspaces",
    "network_mapping": "network_mappings",
    "conversation": "conversations",
    "ontology_operation": "ontology_operation_runs",
    "network_workspace": "network_workspaces",
    "spreadsheet_workspace": "spreadsheet_workspaces",
    "ontology_workspace": "ontology_workspaces",
    "app_workspace": "app_workspaces",
    "published_dataset": "published_datasets",
    "transform": "transforms",
    "workflow_automation": "managed_pipeline_definitions",
    "model_studio": "projects",
}
_HISTORY = {
    "asset_versions": ("asset_kind", "asset_id", "asset"),
    "collab_documents": ("asset_kind", "asset_id", "asset"),
    "workspace_snapshots": (
        "lodge_private.history_workspace_asset_kind(workspace_kind)",
        "workspace_id",
        "workspace",
    ),
    "datatable_schema_snapshots": ("'datatable'", "datatable_id", "datatable"),
    "ontology_operation_input_snapshots": (
        "'ontology_operation'",
        "operation_run_id",
        "ontology_operation",
    ),
}
_VISIBLE = (
    "access_parent_resolved IS TRUE AND (SELECT public.lodge_has_access_principal()) AND ("
    "access_tuple_id IS NULL OR access_tuple_id = ANY (ARRAY("
    "SELECT tuple_id FROM public.principal_visible_tuples)))"
)
# Rows saved before this revision stay as readable as they were while the
# backfill projects them, but only while no access tuple exists anywhere: then
# nothing is restricted and this is the behavior before the revision. The test
# runs per statement, so classifying anything mid-upgrade hides unprojected rows.
_UNPROJECTED_VISIBLE = (
    "(access_parent_resolved IS NULL AND NOT (SELECT public.lodge_access_tuples_exist())) "
    f"OR ({_VISIBLE})"
)


def _sql(name: str) -> str:
    return (Path(__file__).parents[1] / "sql" / name).read_text()


def _set_policy(table: str, expression: str) -> list[str]:
    return [
        f"DROP POLICY IF EXISTS lodge_record_access ON {table};\n"
        f"CREATE POLICY lodge_record_access ON {table} AS RESTRICTIVE FOR ALL "
        f"USING ({expression}) WITH CHECK ({expression})"
    ]


def _history_kind_column(table: str, kind_column: str) -> str:
    if table == "workspace_snapshots":
        return "lodge_private.history_workspace_asset_kind(h.workspace_kind)"
    if kind_column.startswith("'"):
        return kind_column
    return f"h.{kind_column}"


def _prepare_history_tables() -> None:
    """Columns, functions and history-table triggers; touches no busy source table."""

    for table in _HISTORY:
        op.execute(
            f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS project_id uuid "
            "REFERENCES projects(id) ON DELETE CASCADE, "
            "ADD COLUMN IF NOT EXISTS own_access_tuple_id uuid REFERENCES access_tuples(id) "
            "ON DELETE NO ACTION DEFERRABLE INITIALLY DEFERRED, "
            "ADD COLUMN IF NOT EXISTS access_tuple_id uuid REFERENCES access_tuples(id) "
            "ON DELETE NO ACTION DEFERRABLE INITIALLY DEFERRED, "
            "ADD COLUMN IF NOT EXISTS access_parent_resolved boolean, "
            "ADD COLUMN IF NOT EXISTS access_origin_known boolean NOT NULL DEFAULT FALSE"
        )
        op.execute(
            f"CREATE INDEX IF NOT EXISTS ix_{table}_history_effective_access "
            f"ON {table}(access_tuple_id)"
        )
        op.execute(
            f"CREATE INDEX IF NOT EXISTS ix_{table}_history_own_access "
            f"ON {table}(own_access_tuple_id) WHERE own_access_tuple_id IS NOT NULL"
        )
        if table in {"asset_versions", "datatable_schema_snapshots"}:
            op.execute(
                f"CREATE INDEX IF NOT EXISTS ix_{table}_history_project ON {table}(project_id)"
            )
    op.execute(_sql("0689_history_access.sql"))
    op.execute(_sql("0689_history_payload_access.sql"))
    op.execute(_sql("0689_history_graph_access.sql"))
    op.execute(_sql("0689_history_restore_access.sql"))
    for table in _HISTORY:
        for statement in _set_policy(table, _UNPROJECTED_VISIBLE):
            op.execute(statement)
    op.execute(
        "DROP TRIGGER IF EXISTS trg_ontology_operation_input_snapshot_immutable "
        "ON ontology_operation_input_snapshots"
    )
    op.execute(
        "CREATE TRIGGER trg_ontology_operation_input_snapshot_immutable BEFORE UPDATE OF "
        "id, project_id, operation_run_id, sha256, snapshot, created_at "
        "ON ontology_operation_input_snapshots FOR EACH ROW "
        "EXECUTE FUNCTION reject_ontology_operation_input_snapshot_rewrite()"
    )
    op.execute(
        "DROP TRIGGER IF EXISTS lodge_history_graph_input ON ontology_operation_input_snapshots"
    )
    op.execute(
        "CREATE TRIGGER lodge_history_graph_input AFTER INSERT "
        "ON ontology_operation_input_snapshots "
        "FOR EACH ROW EXECUTE FUNCTION lodge_private.capture_history_graph_input_trigger()"
    )
    op.execute("ALTER TABLE asset_versions ALTER COLUMN version_number SET DEFAULT 0")
    op.execute("DROP TRIGGER IF EXISTS aa_lodge_history_number ON asset_versions")
    op.execute(
        "CREATE TRIGGER aa_lodge_history_number BEFORE INSERT OR UPDATE OF "
        "asset_id, version_number, project_branch_id ON asset_versions "
        "FOR EACH ROW EXECUTE FUNCTION lodge_private.allocate_history_version()"
    )
    for table, column in (
        ("asset_versions", "snapshot"),
        ("workspace_snapshots", "state"),
        ("datatable_schema_snapshots", "schema_snapshot"),
    ):
        op.execute(f"DROP TRIGGER IF EXISTS lodge_history_payload_immutable ON {table}")
        op.execute(
            f"CREATE TRIGGER lodge_history_payload_immutable BEFORE UPDATE OF {column} ON {table} "
            f"FOR EACH ROW EXECUTE FUNCTION lodge_history_payload_immutable('{column}')"
        )
    for table, (_, _, mode) in _HISTORY.items():
        op.execute(f"DROP TRIGGER IF EXISTS aa_lodge_history_labels ON {table}")
        op.execute(
            f"CREATE TRIGGER aa_lodge_history_labels BEFORE INSERT OR UPDATE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION lodge_history_label_guard()"
        )
        op.execute(f"DROP TRIGGER IF EXISTS lodge_history_access ON {table}")
        op.execute(
            f"CREATE TRIGGER lodge_history_access BEFORE INSERT OR UPDATE ON {table} "
            f"FOR EACH ROW EXECUTE FUNCTION lodge_private.capture_history_access('{mode}')"
        )


def _record_history_origins(bind) -> None:
    """Stamp each saved row's project and register every source with saved history.

    Registration is committed before any source trigger exists, so from the first
    source write onward a writer sees the registration and serializes with the
    backfill that later projects that source.
    """

    for kind, table in _ASSETS.items():
        project_column = "r.id" if kind == "model_studio" else "r.project_id"
        for history, (kind_column, id_column, mode) in _HISTORY.items():
            if mode not in {"asset", "workspace", kind}:
                continue
            project_assignment = (
                ""
                if history == "ontology_operation_input_snapshots"
                else f"project_id = {project_column}, "
            )
            bind.execute(
                text(
                    f"UPDATE {history} h SET {project_assignment}"
                    "access_origin_known=TRUE "
                    f"FROM {table} r LEFT JOIN projects p ON p.id = {project_column} "
                    f"WHERE {_history_kind_column(history, kind_column)} = :kind "
                    f"AND h.{id_column} = r.id "
                    f"AND (h.project_id IS NULL OR h.project_id = {project_column}) "
                    "AND (h.tenant_id IS NULL OR COALESCE(r.tenant_id, p.tenant_id) IS NULL "
                    "OR h.tenant_id = COALESCE(r.tenant_id, p.tenant_id))"
                ),
                {"kind": kind},
            )
    for history, (kind_column, id_column, _) in _HISTORY.items():
        bind.execute(
            text(
                "INSERT INTO lodge_private.history_access_sources"
                "(project_id, asset_kind, asset_id) "
                f"SELECT DISTINCT h.project_id, {_history_kind_column(history, kind_column)}, "
                f"h.{id_column} FROM {history} h "
                f"WHERE {_history_kind_column(history, kind_column)} IS NOT NULL "
                f"AND h.{id_column} IS NOT NULL ON CONFLICT DO NOTHING"
            )
        )


def _source_trigger_steps(bind) -> list[str]:
    statements: list[str] = []
    for kind, table in _ASSETS.items():
        statements.append(f"DROP TRIGGER IF EXISTS lodge_history_changed ON {table}")
        statements.append(f"DROP TRIGGER IF EXISTS zz_lodge_history_changed ON {table}")
        statements.append(
            f"CREATE TRIGGER zz_lodge_history_changed AFTER INSERT OR UPDATE OR DELETE ON {table} "
            f"FOR EACH ROW EXECUTE FUNCTION lodge_private.propagate_history_access('{kind}')"
        )
    children = (
        bind.execute(
            text(
                "SELECT DISTINCT table_name FROM lodge_private.history_payload_sources() "
                "ORDER BY table_name"
            )
        )
        .scalars()
        .all()
    )
    for table in children:
        for event, transition in (
            ("INSERT", "NEW TABLE AS new_content"),
            ("UPDATE", "OLD TABLE AS old_content NEW TABLE AS new_content"),
            ("DELETE", "OLD TABLE AS old_content"),
        ):
            trigger = f"lodge_history_payload_{event.lower()}"
            statements.append(f"DROP TRIGGER IF EXISTS {trigger} ON {table}")
            statements.append(
                f"CREATE TRIGGER {trigger} AFTER {event} ON {table} REFERENCING {transition} "
                "FOR EACH STATEMENT EXECUTE FUNCTION "
                "lodge_private.propagate_history_payload_access()"
            )
    return trigger_steps(statements)


def _project_saved_history(bind) -> None:
    for table, (kind_column, id_column, _) in _HISTORY.items():
        cursor = None
        processed = 0
        while True:
            rows = bind.execute(
                text(
                    f"SELECT id, {kind_column}, {id_column} FROM {table} "
                    "WHERE access_parent_resolved IS NULL "
                    "AND (:cursor IS NULL OR id > CAST(:cursor AS uuid)) "
                    "ORDER BY id LIMIT 500"
                ),
                {"cursor": str(cursor) if cursor else None},
            ).all()
            if not rows:
                break
            for row_id, kind, _asset_id in rows:
                if kind is None:
                    bind.execute(
                        text(f"UPDATE {table} SET access_parent_resolved=FALSE WHERE id=:id"),
                        {"id": row_id},
                    )
            for kind, asset_id in {(row[1], row[2]) for row in rows if row[1] is not None}:
                bind.execute(
                    text("SELECT lodge_private.refresh_history_access(:kind, :id)"),
                    {"kind": kind, "id": asset_id},
                )
            cursor = rows[-1][0]
            processed += len(rows)
            logging.getLogger("alembic.runtime.migration").info(
                "Projected %s history rows in %s", processed, table
            )


def upgrade() -> None:
    bind = op.get_bind()
    _prepare_history_tables()
    _record_history_origins(bind)
    # Source tables are written constantly; each trigger goes in on its own short
    # transaction, retried until in-flight writers release their locks.
    execute_with_lock_retries(op, _source_trigger_steps(bind))
    # Graph reads lock their source rows, so each capture is its own retried step.
    graph_ids = (
        bind.execute(text("SELECT id FROM ontology_operation_input_snapshots ORDER BY id"))
        .scalars()
        .all()
    )
    execute_with_lock_retries(
        op,
        [
            f"SELECT lodge_private.capture_history_graph_inputs('{snapshot_id}'::uuid, TRUE)"
            for snapshot_id in graph_ids
        ],
    )
    with op.get_context().autocommit_block():
        _project_saved_history(bind)
    for table in _HISTORY:
        pending = bind.scalar(
            text(f"SELECT EXISTS(SELECT 1 FROM {table} WHERE access_parent_resolved IS NULL)")
        )
        if pending:
            raise RuntimeError(f"history access projection is incomplete for {table}")
    execute_with_lock_retries(
        op, [step for table in _HISTORY for step in _set_policy(table, _VISIBLE)]
    )


def downgrade() -> None:
    op.execute("LOCK TABLE access_tuples IN SHARE MODE")
    if op.get_bind().scalar(text("SELECT EXISTS(SELECT 1 FROM access_tuples)")):
        raise RuntimeError("cannot deactivate history access while access tuples exist")
    op.execute("DROP TRIGGER aa_lodge_history_number ON asset_versions")
    op.execute("ALTER TABLE asset_versions ALTER COLUMN version_number DROP DEFAULT")
    op.execute("DROP FUNCTION lodge_private.allocate_history_version()")
    for table in ("asset_versions", "workspace_snapshots", "datatable_schema_snapshots"):
        op.execute(f"DROP TRIGGER lodge_history_payload_immutable ON {table}")
    op.execute("DROP FUNCTION lodge_history_payload_immutable()")
    op.execute("DROP TRIGGER lodge_history_graph_input ON ontology_operation_input_snapshots")
    op.execute("DROP FUNCTION lodge_private.capture_history_graph_input_trigger()")
    op.execute("DROP FUNCTION lodge_private.capture_history_graph_inputs(uuid, boolean)")
    op.execute(
        "DROP FUNCTION lodge_private.refresh_history_graph_inputs"
        "(text, uuid, uuid[], uuid, boolean)"
    )
    op.execute("DROP FUNCTION lodge_private.history_graph_inputs_resolved(text, uuid)")
    op.execute("DROP FUNCTION lodge_private.history_graph_access_ids(uuid, text, uuid[])")
    op.execute(
        "DROP FUNCTION lodge_private.move_history_graph_input_source(text, uuid, uuid, uuid)"
    )
    op.execute("DROP TABLE lodge_private.history_graph_inputs")
    children = (
        op.get_bind()
        .execute(text("SELECT DISTINCT table_name FROM lodge_private.history_payload_sources()"))
        .scalars()
        .all()
    )
    for table in children:
        for event in ("insert", "update", "delete"):
            op.execute(f"DROP TRIGGER lodge_history_payload_{event} ON {table}")
    op.execute("DROP FUNCTION lodge_private.propagate_history_payload_access()")
    for table in _ASSETS.values():
        op.execute(f"DROP TRIGGER zz_lodge_history_changed ON {table}")
    for table in _HISTORY:
        op.execute(f"DROP POLICY lodge_record_access ON {table}")
        op.execute(f"DROP TRIGGER lodge_history_access ON {table}")
        op.execute(f"DROP TRIGGER aa_lodge_history_labels ON {table}")
        op.execute(
            f"ALTER TABLE {table} DROP COLUMN own_access_tuple_id, "
            "DROP COLUMN access_tuple_id, "
            "DROP COLUMN access_parent_resolved, DROP COLUMN access_origin_known"
        )
    for table in ("asset_versions", "datatable_schema_snapshots"):
        op.execute(f"ALTER TABLE {table} DROP COLUMN project_id")
    op.execute("DROP FUNCTION lodge_private.propagate_history_access()")
    op.execute(
        "DROP FUNCTION lodge_private.refresh_history_access"
        "(text, uuid, uuid[], uuid, uuid, boolean, uuid[])"
    )
    op.execute("DROP FUNCTION lodge_private.capture_history_access()")
    op.execute("DROP FUNCTION lodge_inherit_history_access(text, uuid, uuid)")
    op.execute("DROP FUNCTION lodge_promote_asset_history(text, uuid, uuid, uuid)")
    op.execute("DROP FUNCTION lodge_promote_operation_input_history(uuid, uuid[])")
    op.execute("DROP FUNCTION lodge_private.history_caller_can_read(uuid, uuid, uuid)")
    op.execute("DROP FUNCTION lodge_private.history_caller_is_privileged()")
    op.execute("DROP FUNCTION lodge_history_label_guard()")
    op.execute("DROP FUNCTION lodge_private.history_source_state(text, uuid)")
    op.execute("DROP FUNCTION lodge_private.history_payload_requirement(uuid, text, uuid, uuid)")
    op.execute("DROP FUNCTION lodge_private.history_payload_sources(text)")
    op.execute("DROP FUNCTION lodge_private.history_workspace_asset_kind(text)")
    op.execute("DROP FUNCTION lodge_private.lock_history_source_rows(text, uuid[])")
    op.execute("DROP FUNCTION public.lodge_access_tuples_exist()")
    op.execute("DROP INDEX lodge_private.ix_asset_access_instances_asset")
    op.execute("DROP TABLE lodge_private.history_access_sources")
    op.execute(
        "DROP TRIGGER trg_ontology_operation_input_snapshot_immutable "
        "ON ontology_operation_input_snapshots"
    )
    op.execute(
        "CREATE TRIGGER trg_ontology_operation_input_snapshot_immutable BEFORE UPDATE "
        "ON ontology_operation_input_snapshots FOR EACH ROW "
        "EXECUTE FUNCTION reject_ontology_operation_input_snapshot_rewrite()"
    )
