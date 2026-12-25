"""An agent task run for project A cannot reach project B through its tools.

Pipeline agent steps and agent-backed operations run unattended as their actor.
Project-scoped API keys can create and start them, so an agent holding the
actor's full identity would let a one-project key escalate to everything its
owner can reach. ``auth_user_for`` therefore hands the loop a principal shaped
like a project-scoped key's: an allowlist of the run's project, ``is_admin``
suppressed, no HTTP scopes, and ``delegated_project_authority`` so the actor's
own authority still applies inside that one project.

The world is the hardest case: the actor is a system admin who owns both
projects, so the allowlist is the only thing between the agent and project B.
"""

from __future__ import annotations

import ast
import pathlib
import uuid

import pytest
from sqlmodel import Session

# The app imports this package before the workspace-tab name resolver; importing
# the resolver's side first trips a circular import between the lineage packages.
import backend.api.asset_lineage  # noqa: F401
from backend.core.auth.base import AuthUser
from backend.models.access.users import User
from backend.models.communications.conversations import Conversation
from backend.models.documents.workspaces import DocumentWorkspace
from backend.models.projects.projects import Project
from backend.models.publishing import PublishedDataset
from backend.modules.managed_pipelines.agent_task_conversation import (
    agent_actor,
    auth_user_for,
)

pytestmark = pytest.mark.integration

_REPO_ROOT = pathlib.Path(__file__).resolve().parents[4]


def _run(coro):
    import asyncio

    return asyncio.run(coro)


@pytest.fixture
def other_project(db_session: Session, admin_user: User, project: Project) -> Project:
    other = Project(tenant_id=project.tenant_id, name="Other project", owner_id=admin_user.id)
    db_session.add(other)
    db_session.commit()
    db_session.refresh(other)
    return other


@pytest.fixture
def principal(db_session: Session, admin_user: User, project: Project) -> AuthUser:
    return auth_user_for(agent_actor(db_session, project, admin_user.id), project)


def _conversation(db_session: Session, project: Project, user: User) -> Conversation:
    conversation = Conversation(
        tenant_id=project.tenant_id,
        project_id=project.id,
        user_id=user.id,
        title="agent task",
        visible_in_chat_list=False,
    )
    db_session.add(conversation)
    db_session.commit()
    return conversation


def _tools(session_factory, project: Project, user: User, auth_user: AuthUser, conversation_id):
    from backend.core.agent.context import build_tool_registry

    registry, _ = build_tool_registry(
        project.id,
        user.id,
        conversation_id,
        None,
        None,
        session_factory,
        auth_user=auth_user,
    )
    return {tool.name(): tool for tool in registry.all_tools}


def _publication(
    db_session: Session, project: Project, user: User, *, parent: uuid.UUID | None = None
) -> PublishedDataset:
    row = PublishedDataset(
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_type="network",
        source_id=uuid.uuid4(),
        source_name_at_publish="Network",
        published_by=user.id,
        visibility="org",
        label="Snapshot",
        schema_version=1,
        payload={"schema_version": 1, "nodes": [], "edges": []},
        parent_publication_id=parent,
    )
    db_session.add(row)
    db_session.commit()
    return row


def test_agent_run_principal_is_confined_to_its_project(
    db_session: Session,
    principal: AuthUser,
    project: Project,
    other_project: Project,
) -> None:
    from backend.api.auth.tenant_capabilities import caller_tenant_capabilities
    from backend.core.auth.project_access import (
        get_project_for_owner_access,
        visible_project_ids,
    )
    from backend.core.authz.builtin_roles import PROJECT_SCOPED_CAPABILITIES
    from backend.core.authz.resolver import resolve_project_authz

    assert principal.is_admin is False
    assert principal.granted_project_ids == [project.id]
    # A list, not None: the principal is never mistaken for an interactive session.
    assert principal.granted_scopes == []
    assert principal.tenant_id == project.tenant_id

    own = resolve_project_authz(db_session, project.id, principal)
    assert own is not None and own.capabilities == PROJECT_SCOPED_CAPABILITIES
    assert resolve_project_authz(db_session, other_project.id, principal) is None
    assert visible_project_ids(db_session, principal) == {project.id}
    assert get_project_for_owner_access(db_session, project.id, principal) is not None
    assert get_project_for_owner_access(db_session, other_project.id, principal) is None
    assert caller_tenant_capabilities(principal, tenant_id=project.tenant_id) == frozenset()


def test_agent_run_principal_keeps_only_the_actors_own_project_authority(
    db_session: Session,
    normal_user: User,
    project: Project,
) -> None:
    """Delegation carries the actor's authority, never more: a non-member gets nothing."""
    from backend.core.authz.resolver import resolve_project_authz

    normal_user.tenant_id = project.tenant_id
    db_session.add(normal_user)
    db_session.commit()
    confined = auth_user_for(agent_actor(db_session, project, normal_user.id), project)
    assert resolve_project_authz(db_session, project.id, confined) is None


def test_agent_tool_cannot_open_another_projects_workspace(
    db_session: Session,
    session_factory,
    admin_user: User,
    principal: AuthUser,
    project: Project,
    other_project: Project,
) -> None:
    """``open_workspace_tab`` authorizes an existing id through the principal alone."""
    foreign = DocumentWorkspace(project_id=other_project.id, name="B notes")
    own = DocumentWorkspace(project_id=project.id, name="A notes")
    db_session.add_all([foreign, own])
    db_session.commit()
    conversation = _conversation(db_session, project, admin_user)

    tool = _tools(session_factory, project, admin_user, principal, conversation.id)[
        "open_workspace_tab"
    ]
    refused = _run(
        tool.execute({"workspace_kind": "document_workspace", "workspace_id": str(foreign.id)})
    )
    assert "error" in refused, refused
    opened = _run(
        tool.execute({"workspace_kind": "document_workspace", "workspace_id": str(own.id)})
    )
    assert "error" not in opened, opened

    # The identity these runs carried before confinement reaches project B, so
    # this contract fails if the loop is ever handed the actor's identity again.
    unconfined = AuthUser(
        user_id=str(admin_user.id),
        email=admin_user.email,
        display_name=admin_user.display_name or admin_user.email,
        is_admin=True,
        tenant_id=project.tenant_id,
    )
    leaky = _tools(session_factory, project, admin_user, unconfined, conversation.id)[
        "open_workspace_tab"
    ]
    reached = _run(
        leaky.execute({"workspace_kind": "document_workspace", "workspace_id": str(foreign.id)})
    )
    assert "error" not in reached, reached


def test_agent_tool_cannot_read_another_projects_publications(
    db_session: Session,
    session_factory,
    admin_user: User,
    principal: AuthUser,
    project: Project,
    other_project: Project,
) -> None:
    own = _publication(db_session, project, admin_user)
    foreign = _publication(db_session, other_project, admin_user)
    foreign_child = _publication(db_session, other_project, admin_user, parent=own.id)
    conversation = _conversation(db_session, project, admin_user)
    tool = _tools(session_factory, project, admin_user, principal, conversation.id)[
        "control_publication"
    ]

    for action in ("read", "lineage"):
        result = _run(tool.execute({"action": action, "publication_id": str(foreign.id)}))
        assert "error" in result, (action, result)

    lineage = _run(tool.execute({"action": "lineage", "publication_id": str(own.id)}))
    assert "error" not in lineage, lineage
    child_ids = {row["id"] for row in lineage["children"]}
    assert str(foreign_child.id) not in child_ids


def test_agent_tool_cannot_delete_a_comment_in_another_project(
    db_session: Session,
    session_factory,
    admin_user: User,
    principal: AuthUser,
    project: Project,
    other_project: Project,
) -> None:
    from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
    from backend.core.middleware.tenant_context import tenant_scope
    from backend.models.assets.comments import AssetComment
    from backend.modules.comments.service import post_comment

    foreign_workspace = DocumentWorkspace(project_id=other_project.id, name="B notes")
    db_session.add(foreign_workspace)
    db_session.commit()
    # Authored by the actor, so the service's author check alone would admit it.
    # The comment's row policy admits only a principal who can see the target,
    # so the author writes it as themselves.
    author = AccessPrincipal(kind="user", principal_id=str(admin_user.id))
    with principal_scope(author), tenant_scope(other_project.tenant_id):
        comment = post_comment(
            db_session,
            author_id=admin_user.id,
            asset_kind="document_workspace",
            asset_id=foreign_workspace.id,
            body="keep me",
            tenant_id=other_project.tenant_id,
        )
        db_session.commit()
    conversation = _conversation(db_session, project, admin_user)
    tool = _tools(session_factory, project, admin_user, principal, conversation.id)[
        "control_document_workspace"
    ]

    result = _run(tool.execute({"action": "delete_comment", "comment_id": str(comment.id)}))

    assert result == {"error": "Comment not found"}
    db_session.expire_all()
    with principal_scope(author), tenant_scope(other_project.tenant_id):
        kept = db_session.get(AssetComment, comment.id)
        assert kept is not None and kept.deleted_at is None


def test_agent_tool_cannot_set_another_projects_model_workspace_avatar(
    db_session: Session,
    session_factory,
    admin_user: User,
    principal: AuthUser,
    project: Project,
    other_project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _fake_fetch(url: str):
        return b"\x89PNG\r\n\x1a\n", "image/png"

    monkeypatch.setattr("backend.core.agent.asset_avatar_tool.fetch_public_url", _fake_fetch)
    conversation = _conversation(db_session, project, admin_user)
    tool = _tools(session_factory, project, admin_user, principal, conversation.id)[
        "set_asset_avatar"
    ]

    result = _run(
        tool.execute(
            {
                "kind": "model_studio",
                "asset_id": str(other_project.id),
                "image_url": "https://example.com/a.png",
            }
        )
    )

    assert result["ok"] is False
    assert "different project" in result["error"]


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT query_to_xml('select email from users', true, false, '') FROM ontology_entities",
        "SELECT pg_catalog.table_to_xml('users', true, false, '') FROM ontology_entities",
        "SELECT set_config('search_path', 'public', true) FROM ontology_entities",
        "SELECT set_config /* hidden separator */ ('lodge.principal_id', 'other', true) "
        "FROM ontology_entities",
        "SELECT U&\"set\\005fconfig\"('lodge.principal_id', 'other', true) FROM ontology_entities",
        "SELECT lodge_ensure_vector_collection('forged', 3, 2000) FROM ontology_entities",
        'SELECT "public"."lodge_worker_principal" /* separator */ (\'continue_agent_goal\', null) '
        "FROM ontology_entities",
    ],
)
def test_agent_sql_cannot_execute_a_query_string_past_the_table_allowlist(sql: str) -> None:
    """The allowlist reads FROM/JOIN; a function that runs a string reads anything."""
    from backend.core.agent.project_sql_query_tool import QueryProjectSqlTool

    tool = QueryProjectSqlTool(lambda: None, uuid.uuid4(), [], user_id=uuid.uuid4())
    result = tool._validate(sql)
    assert isinstance(result, dict) and "not allowed" in result["error"], result


def test_pipeline_inputs_drop_a_caller_supplied_stage_blob_marker(
    db_session: Session,
    project: Project,
) -> None:
    """The marker names a storage key the function runner fetches unchecked."""
    from backend.modules.managed_pipelines.function_inputs import (
        STAGE_BLOB_KEY,
        _static_input_assets,
    )

    smuggled = {"blob_key": "documents/elsewhere/secret.bin", "filename": "x.bin"}
    inputs = _static_input_assets(
        db_session,
        project,
        {
            "static_input_assets": [
                {
                    "asset_kind": "not_a_kind",
                    "asset_id": str(uuid.uuid4()),
                    STAGE_BLOB_KEY: smuggled,
                }
            ]
        },
    )
    assert inputs and all(STAGE_BLOB_KEY not in entry for entry in inputs)


def _calls(tree: ast.AST, name: str) -> list[ast.Call]:
    return [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and (getattr(node.func, "id", None) == name or getattr(node.func, "attr", None) == name)
    ]


def _kwarg(call: ast.Call, name: str) -> ast.expr | None:
    return next((kw.value for kw in call.keywords if kw.arg == name), None)


def test_every_agent_task_entrypoint_hands_the_loop_the_confined_principal() -> None:
    """Each ``_run_agent_task`` caller builds ``auth_user`` with ``auth_user_for``."""
    callers = 0
    for path in sorted((_REPO_ROOT / "backend").rglob("*.py")):
        if "/tests/" in str(path):
            continue
        source = path.read_text()
        if "_run_agent_task(" not in source:
            continue
        for func in ast.walk(ast.parse(source)):
            if not isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            calls = [c for c in _calls(func, "_run_agent_task") if c.func is not None]
            if not calls:
                continue
            principals = {
                target.id
                for node in ast.walk(func)
                if isinstance(node, ast.Assign)
                and isinstance(node.value, ast.Call)
                and getattr(node.value.func, "id", None) == "auth_user_for"
                for target in node.targets
                if isinstance(target, ast.Name)
            }
            for call in calls:
                callers += 1
                passed = _kwarg(call, "auth_user")
                assert isinstance(passed, ast.Name) and passed.id in principals, (
                    f"{path.relative_to(_REPO_ROOT)}:{call.lineno} runs an agent task "
                    "without the project-confined principal from auth_user_for"
                )
    assert callers >= 2, "expected the pipeline and operation agent-task entrypoints"

    runtime = ast.parse(
        (_REPO_ROOT / "backend/modules/managed_pipelines/agent_task_runtime.py").read_text()
    )
    run_task = next(
        node
        for node in ast.walk(runtime)
        if isinstance(node, ast.FunctionDef) and node.name == "_run_agent_task"
    )
    for tool_builder in ("build_agent_context", "agent_task_tools"):
        (call,) = _calls(run_task, tool_builder)
        passed = _kwarg(call, "auth_user")
        assert isinstance(passed, ast.Name) and passed.id == "auth_user", tool_builder
