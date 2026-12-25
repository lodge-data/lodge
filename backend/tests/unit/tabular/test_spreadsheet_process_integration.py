import asyncio
import time
import uuid

import pytest

from backend.core.agent.supervised_reads import process_admission as admission
from backend.tests.support.spreadsheet_process_fixtures import (
    committed_workbook as committed_workbook,
)
from backend.tests.support.spreadsheet_process_fixtures import redis_url as redis_url


@pytest.mark.integration
@pytest.mark.asyncio
async def test_isolated_reader_reads_the_authorized_workbook(redis_url, engine, committed_workbook):
    from sqlmodel import Session

    from backend.core.agent.spreadsheet.query_tools import QuerySpreadsheetWorkspaceTool
    from backend.core.auth.base import AuthUser
    from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
    from backend.core.middleware.tenant_context import tenant_scope

    user_id, project_id, workspace_id, tenant_id = committed_workbook
    user = AuthUser(
        user_id=str(user_id),
        email=f"{user_id}@test.local",
        display_name="Reader",
        tenant_id=tenant_id,
    )
    tool = QuerySpreadsheetWorkspaceTool(lambda: Session(engine), project_id, auth_user=user)
    with tenant_scope(tenant_id), principal_scope(AccessPrincipal("user", str(user_id))):
        result = await tool.execute({"action": "read", "workspace_id": str(workspace_id)})
    assert result.get("name") == "Reader workbook", result


@pytest.mark.integration
@pytest.mark.asyncio
async def test_request_byte_limit_refuses_before_launch(
    redis_url, engine, committed_workbook, monkeypatch
):
    from sqlmodel import Session

    from backend.core.agent.spreadsheet.query_tools import QuerySpreadsheetWorkspaceTool
    from backend.core.agent.supervised_reads import process_runtime
    from backend.core.auth.base import AuthUser
    from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
    from backend.core.middleware.tenant_context import tenant_scope

    async def unexpected_launch(*args, **kwargs):
        pytest.fail("oversized request reached the reader process")

    monkeypatch.setattr(process_runtime, "_MAX_REQUEST", 1)
    monkeypatch.setattr(process_runtime, "run_reader_process", unexpected_launch)
    user_id, project_id, workspace_id, tenant_id = committed_workbook
    user = AuthUser(
        user_id=str(user_id),
        email=f"{user_id}@test.local",
        display_name="Reader",
        tenant_id=tenant_id,
    )
    tool = QuerySpreadsheetWorkspaceTool(lambda: Session(engine), project_id, auth_user=user)
    with tenant_scope(tenant_id), principal_scope(AccessPrincipal("user", str(user_id))):
        result = await tool.execute({"action": "read", "workspace_id": str(workspace_id)})
    assert result["code"] == "spreadsheet_read_limit"


@pytest.mark.integration
@pytest.mark.asyncio
@pytest.mark.parametrize("committed_workbook", ["oversized_response"], indirect=True)
async def test_reader_reports_an_oversized_response(redis_url, engine, committed_workbook):
    from sqlmodel import Session

    from backend.core.agent.spreadsheet.query_tools import QuerySpreadsheetWorkspaceTool
    from backend.core.auth.base import AuthUser
    from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
    from backend.core.middleware.tenant_context import tenant_scope

    user_id, project_id, workspace_id, tenant_id = committed_workbook
    user = AuthUser(
        user_id=str(user_id),
        email=f"{user_id}@test.local",
        display_name="Reader",
        tenant_id=tenant_id,
    )
    tool = QuerySpreadsheetWorkspaceTool(lambda: Session(engine), project_id, auth_user=user)
    with tenant_scope(tenant_id), principal_scope(AccessPrincipal("user", str(user_id))):
        result = await tool.execute(
            {
                "action": "read_range",
                "workspace_id": str(workspace_id),
                "sheet_id": "s1",
                "range": "A1",
            }
        )
    assert result["code"] == "spreadsheet_read_limit", result
    assert "byte budget" in result["error"]


@pytest.mark.integration
@pytest.mark.asyncio
async def test_isolated_reader_returns_pipeline_evidence(
    redis_url, engine, owner_engine, committed_workbook
):
    from sqlmodel import Session

    from backend.core.agent.pipeline_read_evidence import ReadEvidence, restored_read_evidence
    from backend.core.agent.spreadsheet.query_tools import QuerySpreadsheetWorkspaceTool
    from backend.core.auth.base import AuthUser
    from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
    from backend.core.middleware.tenant_context import tenant_scope
    from backend.models.pipelines import ManagedPipelineRunNode
    from backend.models.projects.projects import Project

    user_id, project_id, workspace_id, tenant_id = committed_workbook
    user = AuthUser(
        user_id=str(user_id),
        email=f"{user_id}@test.local",
        display_name="Reader",
        tenant_id=tenant_id,
    )
    with Session(owner_engine) as session:
        project = session.get(Project, project_id)
    node = ManagedPipelineRunNode(
        run_id=uuid.uuid4(),
        definition_id=uuid.uuid4(),
        project_id=project_id,
        node_key="reader",
        node_type="agent_run",
    )
    evidence = ReadEvidence(project, node, user_id, "call", "reader")
    tool = QuerySpreadsheetWorkspaceTool(lambda: Session(engine), project_id, auth_user=user)
    with (
        tenant_scope(tenant_id),
        principal_scope(AccessPrincipal("user", str(user_id))),
        restored_read_evidence(evidence),
    ):
        result = await tool.execute({"action": "read", "workspace_id": str(workspace_id)})
    assert result.get("name") == "Reader workbook", result
    assert any(value["asset_id"] == str(workspace_id) for value in evidence.sources.values())


@pytest.mark.integration
@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["agent", "embed"])
async def test_isolated_reader_respects_operation_restrictions(
    redis_url, engine, owner_engine, committed_workbook, operation
):
    from contextlib import nullcontext

    from sqlalchemy import text
    from sqlmodel import Session

    from backend.core.agent.spreadsheet.query_tools import QuerySpreadsheetWorkspaceTool
    from backend.core.auth.base import AuthUser
    from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
    from backend.core.middleware.tenant_context import tenant_scope
    from backend.models.projects.projects import Project
    from backend.models.tables.spreadsheets import SpreadsheetWorkspace
    from backend.modules.permissions.disclosure import public_disclosure
    from backend.tests.support.guest_access import define_dimension, restrict_operation

    user_id, project_id, workspace_id, tenant_id = committed_workbook
    visible_id = uuid.UUID(int=workspace_id.int + 1)
    with Session(owner_engine) as session:
        session.add(
            SpreadsheetWorkspace(
                id=visible_id,
                tenant_id=tenant_id,
                project_id=project_id,
                name="Visible workbook",
                state_json={"sheets": {}},
            )
        )
        session.flush()
        project = session.get(Project, project_id)
        defined = define_dimension(session, project, "reader-test", ["staff"])
        restrict_operation(
            session, defined, "spreadsheet_workspace", workspace_id, operation, "staff"
        )
        session.execute(text("RESET ROLE"))
        session.commit()
    user = AuthUser(
        user_id=str(user_id),
        email=f"{user_id}@test.local",
        display_name="Reader",
        tenant_id=tenant_id,
    )
    tool = QuerySpreadsheetWorkspaceTool(lambda: Session(engine), project_id, auth_user=user)
    release = public_disclosure() if operation == "embed" else nullcontext()
    with tenant_scope(tenant_id), principal_scope(AccessPrincipal("user", str(user_id))), release:
        result = await tool.execute({"action": "read", "workspace_id": str(workspace_id)})
        listing = await tool.execute({"action": "list", "limit": 1})
    assert "not found" in result["error"]
    assert [row["id"] for row in listing["rows"]] == [str(visible_id)]
    assert listing["has_more"] is False


@pytest.mark.integration
@pytest.mark.asyncio
@pytest.mark.parametrize("stop", ["cancel", "timeout", "stalled"])
async def test_stopping_reader_terminates_the_real_database_statement(
    redis_url, owner_engine, runtime_database_url, committed_workbook, monkeypatch, stop
):
    from sqlalchemy import create_engine, text
    from sqlmodel import Session

    from backend.core.agent.spreadsheet.query_tools import QuerySpreadsheetWorkspaceTool
    from backend.core.agent.supervised_reads import process_runtime
    from backend.core.auth.base import AuthUser
    from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
    from backend.core.middleware.tenant_context import tenant_scope

    user_id, project_id, workspace_id, tenant_id = committed_workbook
    user = AuthUser(
        user_id=str(user_id),
        email=f"{user_id}@test.local",
        display_name="Reader",
        tenant_id=tenant_id,
    )
    monkeypatch.setattr(admission.settings, "database_url", runtime_database_url)
    monkeypatch.setattr(process_runtime, "_WATCHDOG_SECONDS", 8 if stop == "stalled" else 15)
    engine = create_engine(runtime_database_url)
    tool = QuerySpreadsheetWorkspaceTool(lambda: Session(engine), project_id, auth_user=user)
    try:
        with owner_engine.connect() as locker:
            locker.execute(text("LOCK TABLE spreadsheet_workspaces IN ACCESS EXCLUSIVE MODE"))
            with tenant_scope(tenant_id), principal_scope(AccessPrincipal("user", str(user_id))):
                task = asyncio.create_task(
                    tool.execute({"action": "read", "workspace_id": str(workspace_id)})
                )
                for _ in range(150):
                    with owner_engine.connect() as monitor:
                        waiting = monitor.scalar(
                            text(
                                "SELECT count(*) FROM pg_stat_activity "
                                "WHERE application_name LIKE 'lodge-sheet-%' "
                                "AND wait_event_type = 'Lock'"
                            )
                        )
                    if waiting:
                        break
                    if task.done():
                        pytest.fail(f"reader exited before waiting: {task.result()}")
                    await asyncio.sleep(0.1)
                assert waiting, "reader never blocked on the test lock"
                if stop == "cancel":
                    task.cancel()
                    with pytest.raises(asyncio.CancelledError):
                        await task
                else:
                    if stop == "stalled":
                        # The caller cannot run cleanup while its event loop is stalled.
                        time.sleep(10)
                        with owner_engine.connect() as monitor:
                            while_stalled = monitor.scalar(
                                text(
                                    "SELECT count(*) FROM pg_stat_activity "
                                    "WHERE application_name LIKE 'lodge-sheet-%' "
                                    "AND application_name <> 'lodge-sheet-cancel'"
                                )
                            )
                    result = await asyncio.wait_for(task, 20)
                    assert "time limit" in result["error"] or "stopped" in result["error"]
                    if stop == "stalled":
                        assert while_stalled == 0
                with owner_engine.connect() as monitor:
                    remaining = monitor.scalar(
                        text(
                            "SELECT count(*) FROM pg_stat_activity "
                            "WHERE application_name LIKE 'lodge-sheet-%' "
                            "AND application_name <> 'lodge-sheet-cancel'"
                        )
                    )
                assert remaining == 0
    finally:
        engine.dispose()
