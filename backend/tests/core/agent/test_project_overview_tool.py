"""get_project_overview reads a bounded summary through the agent's authority."""

from __future__ import annotations

import asyncio
import uuid

import pytest
from sqlalchemy import event
from sqlmodel import Session

from backend.core.agent.context import build_agent_context
from backend.core.agent.pipeline_read_evidence import _ACTIVE
from backend.core.agent.project_context import (
    PROJECT_CONTEXT_MAX_CHARS,
    load_project_context,
)
from backend.core.agent.project_overview_tool import TOP_ENTITY_TYPES, TOP_TABLES
from backend.core.agent.tool_discovery import initially_visible_tools
from backend.core.sandbox import os_launch
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _available_shell_sandbox(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(os_launch, "resolve_isolation_mode", lambda: None)


def _seed(db_session: Session, project: Project, *, types: int, per_type: int, tables: int) -> None:
    for type_number in range(types):
        for row in range(per_type + type_number):
            db_session.add(
                Entity(
                    project_id=project.id,
                    tenant_id=project.tenant_id,
                    entity_type=f"type_{type_number:02d}",
                    canonical_name=f"Record {type_number}-{row}",
                    mention_count=1,
                )
            )
    for table_number in range(tables):
        db_session.add(
            DataTable(
                project_id=project.id,
                tenant_id=project.tenant_id,
                display_name=f"Table {table_number:02d}",
                pg_table_name=f"data_{uuid.uuid4().hex[:12]}_t{table_number}",
                columns=[{"name": "id", "type": "integer"}],
                row_count=1000 + table_number,
                source_filename="t.csv",
                status="active",
            )
        )
    db_session.commit()


def _overview_tool(session_factory, project: Project, user: User):
    tools, _sources = build_agent_context(
        project_id=project.id,
        user_id=user.id,
        conversation_id=uuid.uuid4(),
        embedder=None,
        vectors=None,
        session_factory=session_factory,
        auth_user=user,
    )
    visible = {tool.name(): tool for tool in initially_visible_tools(tools)}
    return visible["get_project_overview"], tools


def test_overview_ranks_and_bounds_every_list(
    db_session: Session, session_factory, project: Project, admin_user: User
) -> None:
    _seed(db_session, project, types=TOP_ENTITY_TYPES + 3, per_type=1, tables=TOP_TABLES + 2)
    tool, _tools = _overview_tool(session_factory, project, admin_user)

    overview = asyncio.run(tool.execute({}))

    assert "error" not in overview, overview
    assert overview["project"]["name"] == project.name
    assert overview["branch"]["name"] == "Main"
    types = overview["entity_types"]
    assert types["total"] == TOP_ENTITY_TYPES + 3
    assert len(types["items"]) == TOP_ENTITY_TYPES
    # More records per type for higher type numbers, so the largest ranks first.
    assert types["items"][0]["name"] == f"type_{TOP_ENTITY_TYPES + 2:02d}"
    records = sum(1 + n for n in range(TOP_ENTITY_TYPES + 3))
    assert overview["asset_counts"]["Entities"] == records
    tables = overview["tables"]
    assert tables["total"] == TOP_TABLES + 2
    assert len(tables["items"]) == TOP_TABLES
    assert tables["items"][0]["name"] == f"Table {TOP_TABLES + 1:02d}"
    assert "unavailable_sections" not in overview


def test_overview_restores_the_session_statement_timeout(
    db_session: Session, session_factory, project: Project, admin_user: User
) -> None:
    from sqlalchemy import text

    from backend.core.agent.project_overview_tool import read_project_overview

    _seed(db_session, project, types=2, per_type=1, tables=1)
    tool, _tools = _overview_tool(session_factory, project, admin_user)
    caller = tool.wrapped_tool._auth_user
    with session_factory() as session:
        session.execute(text("SET LOCAL statement_timeout = 0"))

        read_project_overview(session, project.id, caller)

        assert session.execute(text("SHOW statement_timeout")).scalar() == "0"


def test_overview_statement_count_does_not_grow_with_project_size(
    db_session: Session, session_factory, project: Project, admin_user: User
) -> None:
    tool, _tools = _overview_tool(session_factory, project, admin_user)
    engine = db_session.get_bind()
    statements: list[str] = []

    def record(_conn, _cursor, statement, *_args) -> None:
        statements.append(statement)

    def count_for_current_size() -> int:
        statements.clear()
        event.listen(engine, "before_cursor_execute", record)
        try:
            result = asyncio.run(tool.execute({}))
        finally:
            event.remove(engine, "before_cursor_execute", record)
        assert "error" not in result, result
        return len(statements)

    _seed(db_session, project, types=2, per_type=2, tables=1)
    small = count_for_current_size()
    _seed(db_session, project, types=6, per_type=40, tables=8)
    large = count_for_current_size()

    assert large == small


def test_project_context_block_from_the_authorized_tool_is_bounded(
    db_session: Session, session_factory, project: Project, admin_user: User
) -> None:
    _seed(db_session, project, types=TOP_ENTITY_TYPES + 3, per_type=1, tables=TOP_TABLES + 2)
    _tool, tools = _overview_tool(session_factory, project, admin_user)

    block = asyncio.run(load_project_context(tools))

    assert block is not None
    assert len(block) <= PROJECT_CONTEXT_MAX_CHARS
    assert project.name in block
    assert f"of {TOP_ENTITY_TYPES + 3})" in block


def test_overview_refuses_inside_a_pipeline_evidence_scope(
    session_factory, project: Project, admin_user: User
) -> None:
    tool, _tools = _overview_tool(session_factory, project, admin_user)
    token = _ACTIVE.set(object())  # type: ignore[arg-type]
    try:
        from backend.core.agent.project_overview_tool import read_project_overview

        with session_factory() as session, pytest.raises(Exception, match="pipeline agent"):
            read_project_overview(session, project.id, admin_user)
    finally:
        _ACTIVE.reset(token)


def test_overview_is_denied_to_a_user_without_project_access(
    session_factory, project: Project, admin_user: User, normal_user: User
) -> None:
    tool, _tools = _overview_tool(session_factory, project, admin_user)
    tool._caller = normal_user

    result = asyncio.run(tool.execute({}))

    assert result == {"error": "Permission denied for this project tool."}


def test_overview_lists_only_connectors_the_agent_may_use(
    db_session: Session, session_factory, project: Project, normal_user: User
) -> None:
    from backend.core.agent.project_overview_tool import ProjectOverviewTool
    from backend.core.connectors.security.crypto import encrypt_credentials
    from backend.models.connectors.configs import ConnectorConfig
    from backend.tests.contracts.agent.test_access_role_boundaries import _caller
    from backend.tests.contracts.agent.test_agent_sql_operation_contract import (
        _AGENT_READER,
        _hold_for_agent,
    )

    caller = _caller(db_session, project, normal_user, _AGENT_READER)
    connectors = {
        name: ConnectorConfig(
            tenant_id=project.tenant_id,
            project_id=project.id,
            connector_type="coingecko",
            display_name=name,
            credentials_encrypted=encrypt_credentials({}),
            status="active",
            config_json={},
        )
        for name in ("Shared prices", "Withheld ledger")
    }
    db_session.add_all(connectors.values())
    db_session.commit()
    _hold_for_agent(db_session, project, "connector", connectors["Withheld ledger"].id)
    db_session.commit()

    overview = ProjectOverviewTool(session_factory, project.id, auth_user=caller)._read()

    assert "error" not in overview, overview
    names = [item["name"] for item in overview["connectors"]["items"]]
    assert names == ["Shared prices"]
    assert overview["connectors"]["total"] == 1
    assert "Withheld ledger" not in str(overview)


def test_overview_lists_only_apps_the_agent_may_use(
    db_session: Session, session_factory, project: Project, normal_user: User
) -> None:
    from backend.models.workspaces.app import AppWorkspace
    from backend.tests.contracts.agent.test_access_role_boundaries import _caller
    from backend.tests.contracts.agent.test_agent_sql_operation_contract import (
        _AGENT_READER,
        _hold_for_agent,
    )

    caller = _caller(
        db_session, project, normal_user, [*_AGENT_READER, "app.read", "agent.shell.use"]
    )
    apps = {
        name: AppWorkspace(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name=name,
            description=f"{name} description",
        )
        for name in ("Supplier Risk", "Withheld Ops App")
    }
    db_session.add_all(apps.values())
    db_session.commit()
    _hold_for_agent(db_session, project, "app_workspace", apps["Withheld Ops App"].id)
    db_session.commit()

    tools, _sources = build_agent_context(
        project_id=project.id,
        user_id=normal_user.id,
        conversation_id=uuid.uuid4(),
        embedder=None,
        vectors=None,
        session_factory=session_factory,
        auth_user=caller,
    )
    visible = {tool.name(): tool for tool in initially_visible_tools(tools)}
    overview = asyncio.run(visible["get_project_overview"].execute({}))

    assert "error" not in overview, overview
    assert [item["name"] for item in overview["apps"]["items"]] == ["Supplier Risk"]
    assert overview["apps"]["total"] == 1
    assert overview["asset_counts"].get("Apps") == 1
    assert "Withheld Ops App" not in str(overview)


def test_partial_visibility_caller_gets_governed_overview_and_project_context(
    db_session: Session, session_factory, project: Project, normal_user: User, admin_user: User
) -> None:
    from backend.core.middleware.principal_context import AccessPrincipal
    from backend.models.workspaces.app import AppWorkspace
    from backend.tests.contracts.agent.test_access_role_boundaries import _caller
    from backend.tests.contracts.agent.test_agent_sql_operation_contract import _AGENT_READER
    from backend.tests.support.guest_access import (
        define_dimension,
        grant_principal,
        restrict_entity,
    )

    caller = _caller(
        db_session, project, normal_user, [*_AGENT_READER, "app.read", "agent.shell.use"]
    )
    defined = define_dimension(db_session, project, "region", ["WEST", "SECRET"])
    visible_entity = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="account",
        canonical_name="Visible Account",
        mention_count=1,
    )
    hidden_entity = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="secret_ledger",
        canonical_name="Hidden Ledger",
        mention_count=1,
    )
    app = AppWorkspace(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Clear to Build",
        description="Checks parts availability",
    )
    db_session.add_all([visible_entity, hidden_entity, app])
    db_session.flush()
    restrict_entity(db_session, defined, visible_entity.id, "WEST")
    restrict_entity(db_session, defined, hidden_entity.id, "SECRET")
    grant_principal(db_session, defined, AccessPrincipal("user", str(normal_user.id)), "WEST")
    db_session.commit()

    tools, _sources = build_agent_context(
        project_id=project.id,
        user_id=normal_user.id,
        conversation_id=uuid.uuid4(),
        embedder=None,
        vectors=None,
        session_factory=session_factory,
        auth_user=caller,
    )
    visible = {tool.name(): tool for tool in initially_visible_tools(tools)}
    assert "get_project_overview" in visible

    overview = asyncio.run(visible["get_project_overview"].execute({}))
    assert "error" not in overview, overview
    assert overview["entity_types"]["items"] == [{"name": "account", "count": 1}]
    assert overview["asset_counts"]["Entities"] == 1
    assert [item["name"] for item in overview["apps"]["items"]] == ["Clear to Build"]
    assert "secret_ledger" not in str(overview)

    block = asyncio.run(load_project_context(tools))
    assert block is not None
    assert "Clear to Build" in block
    assert "account 1" in block
    assert "secret_ledger" not in block
