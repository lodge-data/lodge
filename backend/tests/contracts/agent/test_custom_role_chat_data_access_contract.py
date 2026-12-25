"""A custom-role member's project chat can reach the data tools its role delegates.

The research chat withholds the SDK shell from roles without ``agent.shell.use``.
Delegated capabilities must then stay callable as direct tools; listing them as
shell-only deferred entries left the model with kernel tools and nothing to
answer a data question with.
"""

from __future__ import annotations

import asyncio
import uuid

import pytest
from sqlmodel import Session

from backend.core.agent.context import build_agent_context
from backend.core.agent.contracts import Tool
from backend.core.agent.prompts import build_system_prompt
from backend.core.agent.tool_discovery import DeferredTool, initially_visible_tools
from backend.core.auth.base import AuthUser
from backend.core.middleware.principal_context import AccessPrincipal
from backend.core.sandbox import os_launch
from backend.models.access.role_definitions import RoleDefinition
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project
from backend.tests.support.guest_access import define_dimension, grant_principal, restrict_entity
from backend.tests.support.isolated_reader_fixtures import db_session as db_session
from backend.tests.support.isolated_reader_fixtures import engine as engine
from backend.tests.support.isolated_reader_fixtures import owner_engine as owner_engine
from backend.tests.support.isolated_reader_fixtures import (
    reader_database_template as reader_database_template,
)
from backend.tests.support.isolated_reader_fixtures import (
    reader_database_url as reader_database_url,
)
from backend.tests.support.isolated_reader_fixtures import reader_redis as reader_redis

pytestmark = pytest.mark.integration

_KERNEL = {
    "get_goal",
    "create_goal",
    "update_goal",
    "update_plan",
    "await_background_work",
    "load_skill",
}
_OWNER_CAPABILITIES = [
    "project.read",
    "project.member.read",
    "asset.read.metadata",
    "asset.read.content",
    "ontology.schema.read",
    "ontology.workspace.read",
    "ontology.data.read",
    "ontology.data.write",
    "ontology.sensitive.read",
    "ontology.restricted.read",
    "operation.type.read",
    "operation.run.read",
    "operation.run.propose",
    "operation.run.execute",
    "operation.run.approve",
    "operation.rule.read",
    "app.read",
    "agent.use",
    "agent.tool.read",
    "model.read",
    "model.infer",
    "pipeline.read",
    "transform.write",
    "asset.write.content",
]
_REP_CAPABILITIES = [
    "project.read",
    "project.member.read",
    "asset.read.metadata",
    "ontology.schema.read",
    "ontology.data.read",
    "operation.run.read",
    "app.read",
    "agent.use",
    "agent.tool.read",
    "model.read",
]


@pytest.fixture(autouse=True)
def _available_shell_sandbox(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(os_launch, "resolve_isolation_mode", lambda: None)


def _member(
    session: Session, project: Project, admin: User, capabilities: list[str]
) -> tuple[User, RoleDefinition]:
    user = User(
        tenant_id=project.tenant_id,
        email=f"member-{uuid.uuid4().hex[:8]}@example.test",
        display_name="Member",
        hashed_password="x",
        is_active=True,
    )
    role = RoleDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        scope="project",
        key=f"custom-{uuid.uuid4().hex[:8]}",
        name="Custom",
        capabilities=capabilities,
        public_label="member",
        grants_project_read=True,
        created_by=admin.id,
    )
    session.add_all([user, role])
    session.flush()
    session.add(
        ProjectMember(
            tenant_id=project.tenant_id,
            project_id=project.id,
            user_id=user.id,
            role_id=role.id,
            added_by=admin.id,
        )
    )
    session.flush()
    return user, role


def _entity(session: Session, project: Project, entity_type: str, key: str) -> Entity:
    row = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type=entity_type,
        canonical_name=f"{entity_type} {key}",
        properties={"rep_id": key},
    )
    session.add(row)
    session.flush()
    return row


def _chat_tools(session_factory, project: Project, user: User) -> list[Tool]:
    tools, _ = build_agent_context(
        project_id=project.id,
        user_id=user.id,
        conversation_id=uuid.uuid4(),
        embedder=None,
        vectors=None,
        session_factory=session_factory,
        auth_user=AuthUser(
            user_id=str(user.id),
            email=user.email,
            display_name=user.display_name,
            tenant_id=user.tenant_id,
        ),
    )
    return tools


def _reachable_query_ontology(tools: list[Tool], search: str) -> Tool:
    """Return query_ontology only if the model can load it from what it sees."""

    visible = {tool.name(): tool for tool in initially_visible_tools(tools)}
    assert "execute_shell" not in visible
    loaded = asyncio.run(visible["tool_search"].execute({"query": search}))
    assert "query_ontology" in loaded["loaded_tool_names"]
    deferred = {tool.name(): tool for tool in tools if isinstance(tool, DeferredTool)}
    prompt = " ".join(build_system_prompt("Demo", list(visible.values())).split())
    assert "This chat has no shell" in prompt
    assert "persistent sandboxed shell" not in prompt
    return deferred["query_ontology"]


def _names(result: dict) -> set[str]:
    return {row["name"] for row in result["entities"]}


def test_custom_owner_role_without_shell_answers_from_project_records(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    owner, _role = _member(db_session, project, admin_user, _OWNER_CAPABILITIES)
    _entity(db_session, project, "program_commitment", "C-1")
    _entity(db_session, project, "economics", "E-1")
    db_session.commit()

    tools = _chat_tools(session_factory, project, owner)
    query = _reachable_query_ontology(tools, "project records ontology")

    assert "program_commitment C-1" in _names(
        asyncio.run(query.execute({"entity_type": "program_commitment"}))
    )
    assert "economics E-1" in _names(asyncio.run(query.execute({"entity_type": "economics"})))


@pytest.mark.usefixtures("reader_redis")
def test_partially_entitled_custom_role_queries_only_rows_it_may_read(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    rep, _role = _member(db_session, project, admin_user, _REP_CAPABILITIES)
    defined = define_dimension(db_session, project, "rep", ["R-1", "R-2", "OWNER"])
    for entity_type, keys in (("account", ("R-1", "R-2")), ("economics", ("OWNER",))):
        for key in keys:
            row = _entity(db_session, project, entity_type, key)
            restrict_entity(db_session, defined, row.id, key)
    grant_principal(db_session, defined, AccessPrincipal("user", str(rep.id)), "R-1")
    db_session.commit()

    tools = _chat_tools(session_factory, project, rep)
    names = {tool.name() for tool in tools}
    assert names <= _KERNEL | {
        "tool_search",
        "get_project_overview",
        "query_ontology",
        "query_project_sql",
        "search_project_assets",
        "web_search",
        "firecrawl_search",
        "firecrawl_map",
        "firecrawl_scrape",
        "firecrawl_extract",
    }
    overview_tool = next(tool for tool in tools if tool.name() == "get_project_overview")
    overview = asyncio.run(overview_tool.execute({}))
    assert "error" not in overview, overview
    assert overview["entity_types"]["items"] == [{"name": "account", "count": 1}]
    assert "economics" not in str(overview)
    sql = next(tool for tool in tools if tool.name() == "query_project_sql")
    denied = asyncio.run(sql.execute({"action": "sql", "sql": "SELECT * FROM ontology_entities"}))
    assert "error" in denied
    assert "account R-2" not in str(denied)
    query = _reachable_query_ontology(tools, "ontology accounts")

    assert _names(asyncio.run(query.execute({}))) == {"account R-1"}
    assert _names(asyncio.run(query.execute({"entity_type": "account"}))) == {"account R-1"}
    assert asyncio.run(query.execute({"entity_type": "economics"}))["entities"] == []


def test_custom_role_without_agent_tool_read_keeps_only_kernel_tools(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    member, _role = _member(
        db_session, project, admin_user, ["project.read", "ontology.data.read", "agent.use"]
    )
    _entity(db_session, project, "account", "R-9")
    db_session.commit()

    assert {tool.name() for tool in _chat_tools(session_factory, project, member)} <= _KERNEL
