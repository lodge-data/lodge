"""Project SQL runs under the same killable admission as workbook reads."""

import asyncio
import io
import json
import time
import uuid

import pytest

from backend.core.agent.supervised_reads import process_admission as admission
from backend.tests.support.spreadsheet_process_fixtures import (
    committed_workbook as committed_workbook,
)
from backend.tests.support.spreadsheet_process_fixtures import reader_start as reader_start
from backend.tests.support.spreadsheet_process_fixtures import redis_url as redis_url


@pytest.mark.integration
@pytest.mark.asyncio
async def test_sql_catalog_runs_with_the_callers_authority(redis_url, engine, committed_workbook):
    from sqlmodel import Session

    from backend.core.agent.project_sql_query_tool import QueryProjectSqlTool
    from backend.core.auth.base import AuthUser
    from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
    from backend.core.middleware.tenant_context import tenant_scope

    user_id, project_id, _, tenant_id = committed_workbook
    user = AuthUser(
        user_id=str(user_id),
        email=f"{user_id}@test.local",
        display_name="Reader",
        tenant_id=tenant_id,
    )
    tool = QueryProjectSqlTool(
        lambda: Session(engine), project_id, [], user_id=user_id, auth_user=user
    )
    with tenant_scope(tenant_id), principal_scope(AccessPrincipal("user", str(user_id))):
        result = await tool.execute({"action": "catalog", "scope": "tables"})
    assert "error" not in result, result


@pytest.mark.integration
@pytest.mark.asyncio
async def test_sql_reads_authorized_project_data(
    redis_url, reader_start, engine, owner_engine, committed_workbook
):
    from sqlmodel import Session

    from backend.core.agent.pipeline_read_evidence import ReadEvidence, restored_read_evidence
    from backend.core.agent.project_sql_query_tool import QueryProjectSqlTool
    from backend.core.auth.base import AuthUser
    from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
    from backend.core.middleware.tenant_context import tenant_scope
    from backend.models.knowledge.entities import Entity
    from backend.models.pipelines import ManagedPipelineRunNode
    from backend.models.projects.projects import Project

    user_id, project_id, _, tenant_id = committed_workbook
    with Session(owner_engine) as session:
        session.add(
            Entity(
                tenant_id=tenant_id,
                project_id=project_id,
                entity_type="person",
                canonical_name="SQL isolation test",
                properties={},
            )
        )
        session.commit()
        project = session.get(Project, project_id)
    user = AuthUser(
        user_id=str(user_id),
        email=f"{user_id}@test.local",
        display_name="Reader",
        tenant_id=tenant_id,
    )
    tool = QueryProjectSqlTool(
        lambda: Session(engine), project_id, [], user_id=user_id, auth_user=user
    )
    node = ManagedPipelineRunNode(
        run_id=uuid.uuid4(),
        definition_id=uuid.uuid4(),
        project_id=project_id,
        node_key="sql-reader",
        node_type="agent_run",
    )
    evidence = ReadEvidence(project, node, user_id, "call", "query_project_sql")
    with (
        tenant_scope(tenant_id),
        principal_scope(AccessPrincipal("user", str(user_id))),
        restored_read_evidence(evidence),
    ):
        result = await tool.execute(
            {"action": "sql", "sql": "SELECT label FROM ontology_entities", "max_rows": 20}
        )
    assert [row["label"] for row in result["rows"]] == ["SQL isolation test"]
    assert any(source.get("asset_kind") == "sql_relation" for source in evidence.sources.values())


@pytest.mark.integration
@pytest.mark.asyncio
async def test_sql_reads_a_persisted_table_through_the_child(
    redis_url, reader_start, engine, committed_workbook, monkeypatch, tmp_path
):
    import pandas as pd
    from sqlmodel import Session

    from backend.config import settings
    from backend.core.agent.project_sql_query_tool import QueryProjectSqlTool
    from backend.core.auth.base import AuthUser
    from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
    from backend.core.middleware.tenant_context import tenant_scope
    from backend.core.tables.ingestion.core import create_table_from_dataframe

    monkeypatch.setattr(settings, "object_storage_local_root", str(tmp_path))
    monkeypatch.setattr("backend.core.tables.iceberg.catalog._cached_catalog", None)
    user_id, project_id, _, tenant_id = committed_workbook
    user = AuthUser(
        user_id=str(user_id),
        email=f"{user_id}@test.local",
        display_name="Reader",
        tenant_id=tenant_id,
    )
    with tenant_scope(tenant_id), principal_scope(AccessPrincipal("user", str(user_id))):
        with Session(engine) as session:
            table = create_table_from_dataframe(
                session,
                project_id,
                "SQL isolation table",
                pd.DataFrame({"value": [3, 7]}),
                source_filename="input.csv",
            )
            table_name = table.pg_table_name
            table_id = str(table.id)
            session.commit()
        tool = QueryProjectSqlTool(
            lambda: Session(engine), project_id, [], user_id=user_id, auth_user=user
        )
        result = await tool.execute(
            {
                "action": "sql",
                "sql": f"SELECT value FROM {table_name} ORDER BY value",
                "max_rows": 20,
            }
        )
    assert result["rows"] == [{"value": 3}, {"value": 7}]
    assert any(ref.get("id") == table_id for ref in result["source_refs"])


@pytest.mark.integration
@pytest.mark.asyncio
@pytest.mark.parametrize("scope", ["project", "tenant", "global"])
async def test_sql_and_workbook_reads_share_concurrency_limits(
    redis_url, engine, committed_workbook, monkeypatch, scope
):
    from sqlmodel import Session

    from backend.core.agent.project_sql_query_tool import QueryProjectSqlTool
    from backend.core.middleware.tenant_context import tenant_scope

    user_id, project_id, _, tenant_id = committed_workbook
    for setting in (
        "_PROJECT_LIMIT",
        "_REPLICA_LIMIT",
        "_TENANT_LIMIT",
        "_GLOBAL_LIMIT",
        "_TENANT_SAFETY_LIMIT",
        "_LOCAL_LIMIT",
    ):
        monkeypatch.setattr(admission, setting, 20)
    monkeypatch.setattr(admission, f"_{scope.upper()}_LIMIT", 1)
    sql_project = project_id if scope == "project" else uuid.uuid4()
    sql_tenant = uuid.uuid4() if scope == "global" else tenant_id
    tool = QueryProjectSqlTool(lambda: Session(engine), sql_project, [], user_id=user_id)
    with tenant_scope(sql_tenant):
        async with admission.reader_slot(tenant_id, project_id, watchdog_seconds=30):
            result = await tool.execute({"action": "catalog", "scope": "tables"})
    assert "busy" in result["error"]


@pytest.mark.integration
@pytest.mark.asyncio
@pytest.mark.parametrize("stop", ["cancel", "timeout", "stalled", "statement"])
async def test_stopping_sql_kills_the_real_database_statement(
    redis_url,
    reader_start,
    owner_engine,
    runtime_database_url,
    committed_workbook,
    monkeypatch,
    stop,
):
    from sqlalchemy import create_engine, text
    from sqlmodel import Session

    from backend.core.agent.project_sql_query_tool import QueryProjectSqlTool
    from backend.core.agent.supervised_reads import process_runtime
    from backend.core.auth.base import AuthUser
    from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
    from backend.core.middleware.tenant_context import tenant_scope

    user_id, project_id, _, tenant_id = committed_workbook
    user = AuthUser(
        user_id=str(user_id),
        email=f"{user_id}@test.local",
        display_name="Reader",
        tenant_id=tenant_id,
    )
    monkeypatch.setattr(admission.settings, "database_url", runtime_database_url)
    deadline = 30 if stop == "statement" else 15 if stop == "cancel" else 8
    monkeypatch.setattr(process_runtime, "_WATCHDOG_SECONDS", deadline)
    engine = create_engine(runtime_database_url)
    tool = QueryProjectSqlTool(
        lambda: Session(engine), project_id, [], user_id=user_id, auth_user=user
    )
    try:
        with owner_engine.connect() as locker:
            locker.execute(text("LOCK TABLE projects IN ACCESS EXCLUSIVE MODE"))
            with tenant_scope(tenant_id), principal_scope(AccessPrincipal("user", str(user_id))):
                task = asyncio.create_task(tool.execute({"action": "catalog", "scope": "tables"}))
                for _ in range(150):
                    with owner_engine.connect() as monitor:
                        waiting = monitor.scalar(
                            text(
                                "SELECT count(*) FROM pg_stat_activity "
                                "WHERE application_name LIKE 'lodge-sql-%' "
                                "AND wait_event_type = 'Lock'"
                            )
                        )
                    if waiting:
                        break
                    if task.done():
                        pytest.fail(f"SQL reader exited before waiting: {task.result()}")
                    await asyncio.sleep(0.1)
                else:
                    pytest.fail("SQL reader never waited on the locked table")
                if stop == "cancel":
                    task.cancel()
                    with pytest.raises(asyncio.CancelledError):
                        await task
                elif stop == "statement":
                    try:
                        result = await asyncio.wait_for(task, 22)
                    except RuntimeError:
                        pass
                    else:
                        assert "error" in result
                else:
                    if stop == "stalled":
                        time.sleep(10)
                        with owner_engine.connect() as monitor:
                            while_stalled = monitor.scalar(
                                text(
                                    "SELECT count(*) FROM pg_stat_activity "
                                    "WHERE application_name LIKE 'lodge-sql-%'"
                                )
                            )
                        assert while_stalled == 0
                    assert "stopped" in (await task)["error"]
                with owner_engine.connect() as monitor:
                    count = monitor.scalar(
                        text(
                            "SELECT count(*) FROM pg_stat_activity "
                            "WHERE application_name LIKE 'lodge-sql-%'"
                        )
                    )
                assert count == 0
    finally:
        engine.dispose()


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["sql", " sql "])
@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("max_rows", 0),
        ("max_rows", 5001),
        ("max_rows", True),
        ("max_rows", "20"),
        ("offset", -1),
        ("offset", True),
        ("offset", 2**53),
    ],
)
async def test_invalid_sql_page_is_refused_before_admission_or_database(
    monkeypatch, action, field, value
):
    from backend.core.agent.project_sql_query_tool import QueryProjectSqlTool
    from backend.core.agent.supervised_reads import process_runtime

    def session_factory():
        pytest.fail("invalid SQL page opened a session")

    async def launch(**kwargs):
        pytest.fail("invalid SQL page reached the subprocess")

    monkeypatch.setattr(process_runtime, "execute_isolated_reader", launch)
    tool = QueryProjectSqlTool(session_factory, uuid.uuid4(), [])
    arguments = {"action": action, "sql": "SELECT 1", field: value}
    assert field in (await tool.execute(arguments))["error"]
    assert field in tool._execute_sync(arguments)["error"]


@pytest.mark.parametrize(
    "name",
    ["lodge-sql-" + "z" * 32, "lodge-sql-" + "a" * 31, "other-" + "a" * 32],
)
def test_cleanup_refuses_non_reader_session_names_before_connecting(monkeypatch, name):
    from backend.core.agent.supervised_reads import cancel_entry

    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"application_name": name})))

    def connect(*args, **kwargs):
        pytest.fail("invalid session identity reached PostgreSQL")

    monkeypatch.setattr(cancel_entry.psycopg2, "connect", connect)
    with pytest.raises(ValueError, match="reader identity"):
        cancel_entry.main()


def test_sql_page_boundaries_are_inclusive():
    from backend.core.agent.project_sql_query_tool import _page_error

    assert _page_error({"action": "sql", "max_rows": 1}) is None
    assert _page_error({"action": "sql", "max_rows": 5000}) is None
    assert _page_error({"action": "sql"}) is None


@pytest.mark.integration
def test_connection_timeouts_are_set_before_runtime_role_check(runtime_database_url, monkeypatch):
    from sqlalchemy import text

    from backend.core.agent.supervised_reads.reader_entry import _reader_engine
    from backend.core.db import role_validation

    seen = []

    def check(connection, *, system):
        assert system is False
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT current_setting('statement_timeout'), "
                "current_setting('idle_in_transaction_session_timeout')"
            )
            seen.append(cursor.fetchone())

    monkeypatch.setattr(role_validation, "check_connection_role", check)
    engine = _reader_engine(runtime_database_url, "lodge-timeout-test", debug=False)
    try:
        with engine.connect() as connection:
            assert connection.scalar(text("SELECT 1")) == 1
        assert seen == [("15s", "10s")]
    finally:
        engine.dispose()


@pytest.mark.integration
def test_connection_setup_preserves_stricter_database_timeouts(runtime_database_url):
    from sqlalchemy import create_engine

    from backend.core.agent.supervised_reads.reader_entry import _prime_reader_connection

    engine = create_engine(runtime_database_url)
    try:
        connection = engine.raw_connection()
        try:
            with connection.cursor() as cursor:
                cursor.execute("SET statement_timeout = '3s'")
                cursor.execute("SET idle_in_transaction_session_timeout = '5s'")
            connection.commit()
            _prime_reader_connection(connection.driver_connection, None)
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT current_setting('statement_timeout'), "
                    "current_setting('idle_in_transaction_session_timeout')"
                )
                assert cursor.fetchone() == ("3s", "5s")
        finally:
            connection.close()
    finally:
        engine.dispose()


@pytest.mark.integration
def test_reader_engine_checks_the_real_runtime_role(runtime_database_url):
    from sqlalchemy import text

    from backend.core.agent.supervised_reads.reader_entry import _reader_engine

    engine = _reader_engine(runtime_database_url, "lodge-role-test", debug=False)
    try:
        with engine.connect() as connection:
            assert connection.scalar(text("SELECT 1")) == 1
            assert connection.scalar(text("SHOW statement_timeout")) == "15s"
            assert connection.scalar(text("SHOW idle_in_transaction_session_timeout")) == "10s"
    finally:
        engine.dispose()


def test_sql_child_runs_with_a_statement_budget(monkeypatch):
    import pickle
    import sys
    from types import SimpleNamespace

    import redis

    from backend.core.agent import project_sql_query_tool
    from backend.core.agent.supervised_reads import process_context, reader_entry
    from backend.core.db import session as db_session
    from backend.core.db.statement_budget import capture_statement_budget, remaining_budget_seconds
    from backend.models import registry

    class SqlTool:
        def __init__(self, *_args, **_kwargs):
            self._tables_meta = []

        def _execute_sync(self, arguments):
            budget = capture_statement_budget()
            assert budget is not None
            assert budget.statement_ms == 15_000
            assert budget.idle_transaction_ms == 10_000
            assert 0 < remaining_budget_seconds() <= 30
            return arguments

    client = SimpleNamespace(eval=lambda *_: True, close=lambda: None)
    monkeypatch.setattr(redis.Redis, "from_url", lambda *_args, **_kwargs: client)
    monkeypatch.setattr(project_sql_query_tool, "QueryProjectSqlTool", SqlTool)
    monkeypatch.setattr(
        reader_entry,
        "_reader_engine",
        lambda *_args, **_kwargs: SimpleNamespace(dispose=lambda: None),
    )
    monkeypatch.setattr(db_session, "set_session_factory", lambda *_: None)
    monkeypatch.setattr(db_session, "set_control_session_factory", lambda *_: None)
    monkeypatch.setattr(registry, "register_models", lambda: None)
    monkeypatch.setattr(sys, "path", sys.path.copy())
    header = json.dumps(
        {"redis_url": "redis://unused", "keys": [], "token": "x", "ttl_ms": 1000}
    ).encode()
    payload = {
        "database_url": "postgresql://unused",
        "application_name": "test",
        "settings": {},
        "context": process_context.capture_reader_context(),
        "project_id": uuid.uuid4(),
        "user_id": None,
        "auth_user": None,
        "tables_meta": [],
        "reader_kind": "project_sql",
        "arguments": {"action": "catalog"},
    }
    monkeypatch.setattr(
        sys,
        "stdin",
        SimpleNamespace(
            buffer=io.BytesIO(len(header).to_bytes(4, "big") + header + pickle.dumps(payload))
        ),
    )
    assert reader_entry._work()["result"] == {"action": "catalog"}


@pytest.mark.asyncio
async def test_sql_dispatch_uses_supervisor_and_keeps_refreshed_table_metadata(monkeypatch):
    from backend.core.agent.project_sql_query_tool import QueryProjectSqlTool
    from backend.core.agent.supervised_reads import process_runtime

    project_id = uuid.uuid4()
    tool = QueryProjectSqlTool(lambda: None, project_id, [{"old": True}])

    async def launch(**kwargs):
        assert kwargs["reader_kind"] == "project_sql"
        assert kwargs["project_id"] == project_id
        assert kwargs["tables_meta"] == [{"old": True}]
        return {"rows": []}, [{"new": True}]

    monkeypatch.setattr(process_runtime, "execute_isolated_reader", launch)
    assert await tool.execute({"action": "sql", "sql": "SELECT 1"}) == {"rows": []}
    assert tool._tables_meta == [{"new": True}]


@pytest.mark.asyncio
async def test_sql_dispatch_preserves_network_preparation_response(monkeypatch):
    from fastapi import HTTPException

    from backend.core.agent.project_sql_query_tool import QueryProjectSqlTool
    from backend.core.agent.supervised_reads import process_runtime

    async def launch(**kwargs):
        raise HTTPException(status_code=202, detail={"state": "preparing"})

    monkeypatch.setattr(process_runtime, "execute_isolated_reader", launch)
    tool = QueryProjectSqlTool(lambda: None, uuid.uuid4(), [])
    result = await tool.execute({"action": "catalog"})
    assert result["preparation"] == {"state": "preparing"}
