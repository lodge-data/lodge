from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.core.agent.context import build_agent_context, build_tool_registry
from backend.core.agent.delegation import _PARTIAL_VISIBILITY_TOOLS, delegated_agent_tool_names
from backend.core.agent.registry import ConversationContext
from backend.core.auth.base import AuthUser
from backend.core.authz.builtin_roles import PROJECT_SCOPED_CAPABILITIES
from backend.core.middleware.principal_context import AccessPrincipal
from backend.core.sandbox import os_launch
from backend.models.access.role_definitions import RoleDefinition
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project
from backend.modules.permissions import add_member
from backend.tests.support.guest_access import define_dimension, grant_principal, restrict_entity

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _available_shell_sandbox(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(os_launch, "resolve_isolation_mode", lambda: None)


def test_viewer_agent_manifest_is_read_only_and_has_no_shell_or_web(
    db_session: Session,
    session_factory,
    project: Project,
    normal_user: User,
) -> None:
    normal_user.tenant_id = project.tenant_id
    db_session.add(normal_user)
    add_member(db_session, project_id=project.id, user_id=normal_user.id, role="viewer")
    db_session.commit()
    caller = AuthUser(
        user_id=str(normal_user.id),
        email=normal_user.email,
        display_name=normal_user.display_name,
        tenant_id=normal_user.tenant_id,
    )
    tools, _ = build_agent_context(
        project_id=project.id,
        user_id=normal_user.id,
        conversation_id=uuid.uuid4(),
        embedder=None,
        vectors=None,
        session_factory=session_factory,
        auth_user=caller,
        active_workspace_kind="ontology",
    )
    by_name = {tool.name(): tool for tool in tools}
    assert "execute_shell" not in by_name
    assert "web_search" not in by_name
    assert "firecrawl_search" not in by_name
    assert "manage_project_assets" not in by_name
    assert "search_project_assets" in by_name
    kernel = {
        "get_goal",
        "create_goal",
        "update_goal",
        "update_plan",
        "await_background_work",
        "load_skill",
    }
    assert all(tool.is_read_only() for name, tool in by_name.items() if name not in kernel)


def test_administrator_delegation_preserves_every_registered_tool(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    active_workspaces = [
        "network",
        "document_workspace",
        "transform",
        "spreadsheet",
        "operations",
        "ontology",
        "workflow_automation",
        "app",
    ]
    baseline, _ = build_agent_context(
        project_id=project.id,
        user_id=admin_user.id,
        conversation_id=uuid.uuid4(),
        embedder=None,
        vectors=None,
        session_factory=session_factory,
        auth_user=admin_user,
        active_workspaces=active_workspaces,
    )
    registry, _ = build_tool_registry(
        project_id=project.id,
        user_id=admin_user.id,
        conversation_id=uuid.uuid4(),
        embedder=None,
        vectors=None,
        session_factory=session_factory,
        auth_user=admin_user,
    )
    tools = registry.manifest(ConversationContext(active_workspaces=active_workspaces))
    assert delegated_agent_tool_names(tools, PROJECT_SCOPED_CAPABILITIES) == {
        tool.name() for tool in tools
    }
    delegated, _ = build_agent_context(
        project_id=project.id,
        user_id=admin_user.id,
        conversation_id=uuid.uuid4(),
        embedder=None,
        vectors=None,
        session_factory=session_factory,
        auth_user=admin_user,
        active_workspaces=active_workspaces,
    )
    assert {tool.name() for tool in delegated} == {tool.name() for tool in baseline}


def _restricted_entity(db_session: Session, project: Project):
    entity = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="student",
        canonical_name="Restricted student",
        properties={},
    )
    db_session.add(entity)
    db_session.flush()
    defined = define_dimension(db_session, project, "cohort", ["staff"])
    restrict_entity(db_session, defined, entity.id, "staff")
    return defined


def _student_agent(db_session: Session, project: Project, user: User, admin: User) -> AuthUser:
    user.tenant_id = project.tenant_id
    db_session.add(user)
    role = RoleDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        scope="project",
        key=f"student-agent-{uuid.uuid4().hex[:8]}",
        name="Student agent",
        capabilities=[
            "project.read",
            "ontology.data.read",
            "asset.read.metadata",
            "asset.read.content",
            "agent.use",
            "agent.tool.read",
            "agent.tool.write",
            "agent.web.use",
            "agent.shell.use",
        ],
        public_label="member",
        grants_project_read=True,
        created_by=admin.id,
    )
    db_session.add(role)
    db_session.flush()
    db_session.add(
        ProjectMember(project_id=project.id, user_id=user.id, role_id=role.id, added_by=admin.id)
    )
    db_session.commit()
    return AuthUser(
        user_id=str(user.id),
        email=user.email,
        display_name=user.display_name,
        tenant_id=user.tenant_id,
    )


def _agent_tool_names(session_factory, project: Project, user: User, caller: AuthUser) -> set[str]:
    tools, _ = build_agent_context(
        project_id=project.id,
        user_id=user.id,
        conversation_id=uuid.uuid4(),
        embedder=None,
        vectors=None,
        session_factory=session_factory,
        auth_user=caller,
        active_workspace_kind="ontology",
    )
    return {tool.name() for tool in tools}


def test_partially_visible_project_keeps_shell_with_governed_tools(
    db_session: Session,
    session_factory,
    project: Project,
    normal_user: User,
    admin_user: User,
) -> None:
    caller = _student_agent(db_session, project, normal_user, admin_user)
    _restricted_entity(db_session, project)

    names = _agent_tool_names(session_factory, project, normal_user, caller)

    assert "execute_shell" in names
    assert "manage_project_assets" not in names
    assert "web_search" in names
    assert "query_ontology" in names
    assert names <= {
        "execute_shell",
        "read_reddit_thread",
        "inspect_web_image",
        "get_goal",
        "create_goal",
        "update_goal",
        "update_plan",
        "await_background_work",
        "load_skill",
        "tool_search",
        "get_project_overview",
        "query_ontology",
        "search_project_assets",
        "query_project_sql",
        "web_search",
        "firecrawl_search",
        "firecrawl_map",
        "firecrawl_scrape",
        "firecrawl_extract",
    }


def test_restriction_the_caller_is_cleared_for_does_not_narrow_the_agent(
    db_session: Session,
    session_factory,
    project: Project,
    normal_user: User,
    admin_user: User,
) -> None:
    caller = _student_agent(db_session, project, normal_user, admin_user)
    defined = _restricted_entity(db_session, project)
    grant_principal(db_session, defined, AccessPrincipal("user", str(normal_user.id)), "staff")

    names = _agent_tool_names(session_factory, project, normal_user, caller)

    assert "execute_shell" in names
    assert "query_ontology" in names
    assert names - _PARTIAL_VISIBILITY_TOOLS - {"execute_shell", "tool_search"}
