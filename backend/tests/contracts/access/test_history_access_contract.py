"""Stored history uses indexed policies and guarded, metadata-only writes."""

import uuid

import pytest
from sqlalchemy import text

from backend.core.agent.project_sql_query_tool import QueryProjectSqlTool
from backend.modules.assets.registry import all_kinds

pytestmark = pytest.mark.contract
HISTORY = {
    "asset_versions",
    "collab_documents",
    "workspace_snapshots",
    "datatable_schema_snapshots",
    "ontology_operation_input_snapshots",
}


def test_history_reads_use_stored_projection_and_require_a_principal(owner_engine):
    with owner_engine.connect() as connection:
        policies = connection.execute(
            text(
                "SELECT tablename,qual,with_check FROM pg_policies "
                "WHERE policyname='lodge_record_access' AND permissive='RESTRICTIVE'"
            )
        ).all()
    found = set()
    for table, read, write in policies:
        if table not in HISTORY:
            continue
        found.add(table)
        for expression in (read, write):
            assert "access_parent_resolved" in expression
            assert "lodge_has_access_principal" in expression
            assert "access_tuple_id" in expression
            assert "lodge_private" not in expression
    assert found == HISTORY


def test_all_registered_assets_and_history_contents_have_write_hooks(owner_engine):
    with owner_engine.connect() as connection:
        hooks = set(
            connection.execute(
                text(
                    "SELECT c.relname,t.tgname FROM pg_trigger t "
                    "JOIN pg_class c ON c.oid=t.tgrelid "
                    "JOIN pg_namespace n ON n.oid=c.relnamespace "
                    "WHERE n.nspname='public' AND NOT t.tgisinternal"
                )
            ).all()
        )
        for asset in all_kinds():
            assert (asset.table_name, "zz_lodge_history_changed") in hooks
        for table in HISTORY:
            for hook in ("aa_lodge_history_labels", "lodge_history_access"):
                assert (table, hook) in hooks
        for (table,) in connection.execute(
            text("SELECT DISTINCT table_name FROM lodge_private.history_payload_sources()")
        ):
            for event in ("insert", "update", "delete"):
                assert (table, f"lodge_history_payload_{event}") in hooks
        assert ("ontology_operation_input_snapshots", "lodge_history_graph_input") in hooks
        for table in HISTORY - {"collab_documents", "ontology_operation_input_snapshots"}:
            assert (table, "lodge_history_payload_immutable") in hooks
        for table in ("history_access_sources", "history_graph_inputs"):
            assert (
                connection.scalar(
                    text("SELECT relrowsecurity FROM pg_class WHERE oid=CAST(:table AS regclass)"),
                    {"table": "lodge_private." + table},
                )
                is True
            )


def test_operation_snapshot_immutability_covers_every_non_metadata_column(owner_engine):
    mutable = {
        "tenant_id",
        "project_branch_id",
        "own_access_tuple_id",
        "access_tuple_id",
        "access_parent_resolved",
        "access_origin_known",
    }
    with owner_engine.connect() as connection:
        columns = set(
            connection.execute(
                text(
                    "SELECT attname FROM pg_attribute "
                    "WHERE attrelid='ontology_operation_input_snapshots'::regclass "
                    "AND attnum>0 AND NOT attisdropped"
                )
            ).scalars()
        )
        protected = set(
            connection.execute(
                text(
                    "SELECT a.attname FROM pg_trigger t "
                    "JOIN pg_attribute a ON a.attrelid=t.tgrelid "
                    "AND a.attnum=ANY(t.tgattr) "
                    "WHERE t.tgname='trg_ontology_operation_input_snapshot_immutable' "
                    "AND t.tgrelid='ontology_operation_input_snapshots'::regclass"
                )
            ).scalars()
        )
    assert protected == columns - mutable


@pytest.mark.parametrize(
    "name",
    [
        "lodge_inherit_history_access",
        "lodge_promote_asset_history",
        "lodge_promote_operation_input_history",
    ],
)
def test_history_write_helpers_return_no_payload_and_are_denied_to_agent_sql(owner_engine, name):
    with owner_engine.connect() as connection:
        definer, result, config = connection.execute(
            text(
                "SELECT p.prosecdef,pg_get_function_result(p.oid),p.proconfig "
                "FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace "
                "WHERE n.nspname='public' AND p.proname=:name"
            ),
            {"name": name},
        ).one()
    assert definer
    assert result == ("integer" if name == "lodge_promote_operation_input_history" else "void")
    assert "search_path=pg_catalog, public, pg_temp" in config
    tool = QueryProjectSqlTool(None, uuid.uuid4(), [])
    for spelling in (name, f'public."{name.upper()}"'):
        response = tool._validate(f"SELECT {spelling}(NULL,NULL,NULL) FROM entities")
        assert isinstance(response, dict) and "error" in response


def test_history_projection_and_tuple_foreign_keys_have_indexes(owner_engine):
    with owner_engine.connect() as connection:
        for table in HISTORY:
            definitions = (
                connection.execute(
                    text(
                        "SELECT indexdef FROM pg_indexes "
                        "WHERE schemaname='public' AND tablename=:table"
                    ),
                    {"table": table},
                )
                .scalars()
                .all()
            )
            assert any("(access_tuple_id)" in definition for definition in definitions), table
            assert any("(own_access_tuple_id)" in definition for definition in definitions), table
        definitions = (
            connection.execute(
                text(
                    "SELECT indexdef FROM pg_indexes WHERE schemaname='lodge_private' "
                    "AND tablename='history_graph_inputs'"
                )
            )
            .scalars()
            .all()
        )
        for column in ("project_id", "source_tuple_id"):
            assert any(f"({column})" in definition for definition in definitions), column


SNAPSHOT_ENTRY_POINTS = {
    "backend/modules/versions/snapshots/datatable.py": "snapshot_datatable",
    "backend/modules/versions/snapshots/document.py": "snapshot_document",
    "backend/modules/versions/snapshots/document_workspace.py": "snapshot_document_workspace",
    "backend/modules/versions/snapshots/transform.py": "snapshot_transform",
    "backend/modules/versions/snapshots/workspace.py": "snapshot_workspace",
}


@pytest.mark.parametrize("path,function", sorted(SNAPSHOT_ENTRY_POINTS.items()))
def test_every_snapshot_locks_its_source_before_reading_it(path, function):
    """A snapshot that reads its source unlocked can capture a requirement that changed."""
    import ast
    from pathlib import Path

    root = Path(__file__).resolve().parents[4]
    tree = ast.parse((root / path).read_text())
    node = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == function)
    calls = sorted(
        (c.lineno, c.col_offset, c)
        for c in ast.walk(node)
        if isinstance(c, ast.Call)
        and (
            (isinstance(c.func, ast.Name) and c.func.id == "locked_snapshot_source")
            or (
                isinstance(c.func, ast.Attribute)
                and isinstance(c.func.value, ast.Name)
                and c.func.value.id == "session"
            )
        )
    )
    assert calls, f"{function} reads nothing"
    first = calls[0][2]
    assert isinstance(first.func, ast.Name) and first.func.id == "locked_snapshot_source", (
        f"{function} must lock its source with locked_snapshot_source before any other read"
    )
