from __future__ import annotations

import json
import uuid

import pytest
from sqlmodel import Session

from backend.api.research.router import (
    WorkspaceTabsContext,
    _workspace_types_for_tool_manifest,
)
from backend.core.agent.context import build_agent_context
from backend.core.agent.contracts import AgentInvocationContext
from backend.core.agent.loop.tool_branch_scope import ToolBranchScope
from backend.core.agent.manifest_routing import conversation_request_text
from backend.core.agent.project_branch_tool import ProjectBranchTool
from backend.core.agent.prompts import build_system_prompt
from backend.core.agent.tool_discovery import DeferredTool, initially_visible_tools
from backend.core.agent.workspace_capabilities import TabSummary
from backend.core.ontology.branch_scope import (
    current_project_branch_id,
    pin_project_branch,
)
from backend.core.ontology.branch_scope import (
    project_branch_scope as branch_scope,
)
from backend.core.sandbox import os_launch
from backend.models.access.users import User
from backend.models.assets.graph_executions import AssetGraphExecution
from backend.models.communications.agent_goals import ConversationAgentGoal
from backend.models.communications.conversations import (
    Conversation,
    ConversationWorkspaceTab,
    Message,
)
from backend.models.knowledge.entities import Entity
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _available_shell_sandbox(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep manifest contracts independent of host namespace policy."""
    monkeypatch.setattr(os_launch, "resolve_isolation_mode", lambda: None)


def test_tool_manifest_workspace_type_comes_from_active_tab() -> None:
    spreadsheet_id = uuid.uuid4()
    network_id = uuid.uuid4()
    ctx = WorkspaceTabsContext(
        tabs=[
            TabSummary(
                tab_id=uuid.uuid4(),
                position=0,
                workspace_kind="spreadsheet",
                workspace_id=spreadsheet_id,
                is_active=True,
                summary="sheet=s1",
            ),
            TabSummary(
                tab_id=uuid.uuid4(),
                position=1,
                workspace_kind="network",
                workspace_id=network_id,
                is_active=False,
                summary="1 pane",
            ),
        ],
        active_tab_id=None,
        active_workspace_id=None,
        active_workspace_kind=None,
        active_full_state=None,
    )

    assert _workspace_types_for_tool_manifest(ctx) == ["spreadsheet"]


def test_tool_manifest_uses_open_document_workspace_only() -> None:
    ctx = WorkspaceTabsContext(
        tabs=[
            TabSummary(
                tab_id=uuid.uuid4(),
                position=0,
                workspace_kind="document_workspace",
                workspace_id=uuid.uuid4(),
                is_active=True,
                summary="Employee handbook",
            )
        ],
        active_tab_id=None,
        active_workspace_id=None,
        active_workspace_kind=None,
        active_full_state=None,
    )

    assert _workspace_types_for_tool_manifest(ctx) == ["document_workspace"]


def test_agent_context_excludes_inline_table_chart_and_network_tools(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    table = DataTable(
        project_id=project.id,
        display_name="Bitcoin prices",
        pg_table_name=f"data_{project.id.hex[:8]}_bitcoin_prices",
        columns=[
            {"name": "datetime", "type": "timestamp"},
            {"name": "price", "type": "float"},
        ],
        row_count=366,
        source_filename="bitcoin.csv",
        status="active",
    )
    entity = Entity(
        project_id=project.id,
        entity_type="asset",
        canonical_name="Bitcoin",
        mention_count=1,
    )
    db_session.add(table)
    db_session.add(entity)
    db_session.commit()

    tools, _sources = build_agent_context(
        project_id=project.id,
        user_id=admin_user.id,
        conversation_id=uuid.uuid4(),
        embedder=None,
        vectors=None,
        session_factory=session_factory,
        auth_user=admin_user,
        active_workspaces=["network", "transform", "chart"],
    )
    names = {tool.name() for tool in tools}

    assert "build_workspace_asset" in names
    assert "query_project_sql" in names
    assert "traverse_ontology" in names
    assert "network_mapping_control" in names
    assert "control_transform_workspace" in names
    assert "analyze_network" not in names
    assert "exec_project_sql" not in names
    assert "generate_chart" not in names
    assert "query_tables" not in names

    mapping_schema = next(
        tool.schema() for tool in tools if tool.name() == "network_mapping_control"
    )
    assert str(table.id) in mapping_schema["description"]


def test_agent_context_routes_every_provider_from_latest_request_and_goal(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    conversation = Conversation(
        project_id=project.id,
        user_id=admin_user.id,
        title="Enrich packet profiles",
    )
    db_session.add(conversation)
    db_session.flush()
    db_session.add(
        Message(
            conversation_id=conversation.id,
            role="user",
            content="Query the ontology and enrich every packet-linked profile",
        )
    )
    db_session.add(
        ConversationAgentGoal(
            conversation_id=conversation.id,
            project_id=project.id,
            user_id=admin_user.id,
            tenant_id=project.tenant_id,
            objective="Verify complete person and organization relationship coverage",
        )
    )
    db_session.commit()

    tools, _sources = build_agent_context(
        project_id=project.id,
        user_id=admin_user.id,
        conversation_id=conversation.id,
        embedder=None,
        vectors=None,
        session_factory=session_factory,
        auth_user=admin_user,
        active_workspaces=["app"],
    )

    all_names = {tool.name() for tool in tools}
    visible_names = {tool.name() for tool in initially_visible_tools(tools)}
    deferred_names = {tool.name() for tool in tools if isinstance(tool, DeferredTool)}
    assert "execute_shell" in visible_names
    assert "correct_ontology_records" in deferred_names
    assert "control_app_workspace" in deferred_names
    assert "control_workflow_automation" in deferred_names
    assert all_names == visible_names | deferred_names
    # Beside the shell, the model holds the typed read workhorses and
    # tool_search, so any capability can be called as a typed tool.
    assert {
        "get_goal",
        "get_project_overview",
        "search_project_assets",
        "query_ontology",
        "tool_search",
    } <= visible_names
    visible = initially_visible_tools(tools)
    prompt_chars = len(build_system_prompt(project.name, visible, []))
    schema_chars = sum(
        len(json.dumps(tool.schema(), sort_keys=True, separators=(",", ":"), default=str))
        for tool in visible
    )
    routed_chars = prompt_chars + schema_chars
    # Base prompt (~27k) plus goal controls, the shell, tool_search, and the
    # typed read workhorses (overview, search, ontology query and traversal,
    # SQL, there before a project has data): about 4k tokens of schemas buy
    # direct calls with no discovery step.
    # ``load_records`` (~6k) is there too: nearly every build starts by loading
    # someone's data, and finding the way to do it took about 20 calls.
    # Every other capability stays deferred, so this ceiling does not grow
    # with the catalog.
    assert routed_chars < 63_000

    assert (
        conversation_request_text(
            session_factory,
            conversation_id=conversation.id,
            project_id=uuid.uuid4(),
            user_id=admin_user.id,
        )
        is None
    )


def test_an_empty_project_already_has_the_tools_for_data_that_arrives_mid_turn(
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    """A person's first connection or upload lands while the turn is running."""
    tools, _sources = build_agent_context(
        project_id=project.id,
        user_id=admin_user.id,
        conversation_id=uuid.uuid4(),
        embedder=object(),
        vectors=object(),
        session_factory=session_factory,
        auth_user=admin_user,
    )

    names = {tool.name() for tool in tools}
    shell = next(tool for tool in tools if tool.name() == "execute_shell")
    assert {
        "query_project_sql",
        "list_documents",
        "search_documents",
        "verify_document_quote",
    } <= names
    assert "query_project_sql" in shell.capability_names


def test_research_context_can_exclude_model_side_goal_creation(
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    tools, _sources = build_agent_context(
        project_id=project.id,
        user_id=admin_user.id,
        conversation_id=uuid.uuid4(),
        embedder=None,
        vectors=None,
        session_factory=session_factory,
        auth_user=admin_user,
        allow_goal_creation=False,
    )

    names = {tool.name() for tool in tools}
    shell = next(tool for tool in tools if tool.name() == "execute_shell")
    assert "create_goal" not in names
    assert "create_goal" not in shell.capability_names
    assert "get_goal" in names
    assert "update_goal" in names


def test_agent_context_keeps_runner_backed_shell_when_local_namespaces_are_unavailable(
    monkeypatch: pytest.MonkeyPatch,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    def unavailable() -> None:
        raise os_launch.SandboxUnavailableError("host namespaces unavailable")

    monkeypatch.setattr(os_launch, "resolve_isolation_mode", unavailable)

    tools, _sources = build_agent_context(
        project_id=project.id,
        user_id=admin_user.id,
        conversation_id=uuid.uuid4(),
        embedder=None,
        vectors=None,
        session_factory=session_factory,
        auth_user=admin_user,
        request_text="define room and cabinet entity types in the ontology",
        active_workspaces=["ontology"],
        allow_goal_creation=False,
    )

    names = {tool.name() for tool in tools}
    assert "execute_shell" in names
    assert "tool_search" in names
    shell = next(tool for tool in tools if tool.name() == "execute_shell")
    assert "query_ontology_workspace" in shell.capability_names
    assert "control_ontology_workspace" in shell.capability_names
    assert "create_goal" not in names
    assert "create_goal" not in shell.capability_names


def test_project_branch_manifest_matches_main_runtime_tools(
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    main_tools, _main_sources = build_agent_context(
        project_id=project.id,
        user_id=admin_user.id,
        conversation_id=uuid.uuid4(),
        embedder=None,
        vectors=None,
        session_factory=session_factory,
        auth_user=admin_user,
        active_workspaces=[
            "network",
            "document_workspace",
            "transform",
            "spreadsheet",
            "operations",
            "ontology",
            "workflow_automation",
            "app",
        ],
    )
    with branch_scope(uuid.uuid4()):
        tools, _sources = build_agent_context(
            project_id=project.id,
            user_id=admin_user.id,
            conversation_id=uuid.uuid4(),
            embedder=None,
            vectors=None,
            session_factory=session_factory,
            auth_user=admin_user,
            active_workspaces=[
                "network",
                "document_workspace",
                "transform",
                "spreadsheet",
                "operations",
                "ontology",
                "workflow_automation",
                "app",
            ],
        )
    names = {tool.name() for tool in tools}
    assert names == {tool.name() for tool in main_tools}

    assert "control_project_branch" in names
    assert "manage_project_assets" in names
    assert "materialize_artifact" in names
    assert "materialize_ontology_records" in names
    assert "control_ontology_workspace" in names
    assert "control_workflow_automation" in names
    assert "query_app_workspace" in names
    assert "control_app_workspace" in names
    assert "build_workspace_asset" in names

    ontology_schema = next(
        tool.schema() for tool in tools if tool.name() == "control_ontology_workspace"
    )
    ontology_actions = set(ontology_schema["parameters"]["properties"]["action"]["enum"])
    assert {
        "profile_table",
        "create_table_mapping",
        "materialize_table_mapping",
        "retire_table_mapping",
        "pause_table_mapping",
        "resume_table_mapping",
        "preview_table_mapping_purge",
        "purge_table_mapping",
        "list_table_mappings",
        "configure_resolution",
        "start_resolution_run",
        "cancel_resolution_run",
    }.issubset(ontology_actions)
    assert "set_object_states" in ontology_actions

    workflow_schema = next(
        tool.schema() for tool in tools if tool.name() == "control_workflow_automation"
    )
    assert set(workflow_schema["parameters"]["properties"]["action"]["enum"]) == {
        "create_connector",
        "generate_workflow",
        "patch_node",
        "set_triggers_enabled",
        "update_function_source",
        "run",
        "wait_for_run",
        "get_run",
        "cancel_run",
    }
    app_schema = next(tool.schema() for tool in tools if tool.name() == "control_app_workspace")
    assert "run_preview" in app_schema["parameters"]["properties"]["action"]["enum"]
    lifecycle_schema = next(
        tool.schema() for tool in tools if tool.name() == "manage_project_assets"
    )
    assert set(lifecycle_schema["parameters"]["properties"]["action"]["enum"]) == {
        "archive",
        "restore",
        "delete",
        "restore_deleted",
    }
    branch_schema = next(tool.schema() for tool in tools if tool.name() == "control_project_branch")
    assert {"delete", "cancel_run"}.issubset(
        branch_schema["parameters"]["properties"]["action"]["enum"]
    )


@pytest.mark.asyncio
async def test_project_branch_tool_rejects_non_editor_mutations(
    session_factory,
    project: Project,
    normal_user: User,
) -> None:
    tool = ProjectBranchTool(
        session_factory,
        project.id,
        normal_user.id,
        auth_user=normal_user,
    )

    result = await tool.execute({"action": "create", "name": "unauthorized"})

    assert result == {
        "ok": False,
        "error": "You do not have permission to modify this project's branches",
    }


@pytest.mark.asyncio
async def test_project_branch_tool_treats_main_as_checked_out(
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    tool = ProjectBranchTool(
        session_factory,
        project.id,
        admin_user.id,
        auth_user=admin_user,
    )

    result = await tool.execute({"action": "inspect"})

    assert result["ok"] is True
    assert result["branch"] == {
        "id": None,
        "name": "Main",
        "status": "active",
        "is_main": True,
    }


@pytest.mark.asyncio
async def test_project_branch_tool_can_cancel_reported_network_projection_runtime(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="cancel-network-runtime",
    )
    db_session.add(branch)
    db_session.commit()
    with branch_scope(branch.id):
        execution = AssetGraphExecution(
            tenant_id=project.tenant_id,
            project_branch_id=branch.id,
            asset_key="network_graph_projection",
            partition_key=str(project.id),
            dedupe_key=f"{project.tenant_id}\x1f{branch.id}\x1fnetwork_graph_projection\x1f{project.id}",
        )
        db_session.add(execution)
        db_session.commit()
        tool = ProjectBranchTool(
            session_factory,
            project.id,
            admin_user.id,
            auth_user=admin_user,
        )

        result = await tool.execute({"action": "cancel_run", "run_id": str(execution.id)})

    assert result["ok"] is True
    assert result["run"]["kind"] == "asset_graph"
    assert result["run"]["status"] == "cancelled"


@pytest.mark.asyncio
async def test_project_branch_tool_create_atomically_checks_out_for_agent(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    conversation = Conversation(
        project_id=project.id,
        user_id=admin_user.id,
        title="Build the ontology",
    )
    db_session.add(conversation)
    db_session.flush()
    goal = ConversationAgentGoal(
        conversation_id=conversation.id,
        project_id=project.id,
        user_id=admin_user.id,
        objective="Build the ontology",
    )
    db_session.add(goal)
    tab = ConversationWorkspaceTab(
        conversation_id=conversation.id,
        position=0,
        workspace_kind="ontology",
        workspace_id=uuid.uuid4(),
    )
    message = Message(
        conversation_id=conversation.id,
        role="user",
        content="Build the ontology",
    )
    db_session.add(tab)
    db_session.add(message)
    db_session.commit()
    tool = ProjectBranchTool(
        session_factory,
        project.id,
        admin_user.id,
        auth_user=admin_user,
    )
    tool.set_invocation_context(
        AgentInvocationContext(
            conversation_id=conversation.id,
            model_id="gpt-5.6",
            tool_name=tool.name(),
            tool_call_id="branch-create",
            turn_index=1,
            user_id=admin_user.id,
        )
    )

    try:
        result = await tool.execute({"action": "create", "name": "feat/clean-ontology"})
        project_branch_id = uuid.UUID(result["branch"]["id"])

        assert result["ok"] is True
        assert result["checked_out"] is True
        assert current_project_branch_id() == project_branch_id
        db_session.expire_all()
        moved_conversation = db_session.get(Conversation, conversation.id)
        moved_goal = db_session.get(ConversationAgentGoal, goal.id)
        moved_tab = db_session.get(ConversationWorkspaceTab, tab.id)
        moved_message = db_session.get(Message, message.id)
        assert moved_conversation is not None
        assert moved_conversation.project_branch_id == project_branch_id
        assert moved_goal is not None
        assert moved_goal.project_branch_id == project_branch_id
        assert moved_tab is not None
        assert moved_tab.project_branch_id == project_branch_id
        assert moved_message is not None
        assert moved_message.project_branch_id == project_branch_id
    finally:
        pin_project_branch(None)


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["active", "merged"])
async def test_project_branch_tool_returns_the_conversation_to_main(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
    status: str,
) -> None:
    """After its own merge the agent is on a read-only branch and must be able to leave."""
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="feat/finished",
        created_by=admin_user.id,
    )
    db_session.add(branch)
    db_session.commit()
    with branch_scope(branch.id):
        conversation = Conversation(project_id=project.id, user_id=admin_user.id, title="Build")
        db_session.add(conversation)
        db_session.flush()
        message = Message(conversation_id=conversation.id, role="user", content="Build")
        db_session.add(message)
        db_session.commit()
        assert message.project_branch_id == branch.id
    branch.status = status
    db_session.commit()
    tool = ProjectBranchTool(session_factory, project.id, admin_user.id, auth_user=admin_user)
    tool.set_invocation_context(
        AgentInvocationContext(
            conversation_id=conversation.id,
            model_id="gpt-5.6",
            tool_name=tool.name(),
            tool_call_id="switch",
            turn_index=1,
            user_id=admin_user.id,
        )
    )
    scope = ToolBranchScope(branch_id=branch.id)

    pin_project_branch(branch.id)
    try:
        result = await tool.execute({"action": "switch_to_main"})
        assert result["ok"] is True
        assert result["branch"]["is_main"] is True
        assert current_project_branch_id() is None
        scope.observe_result(tool.name(), result)
        assert scope.branch_id is None
        db_session.expire_all()
        assert db_session.get(Conversation, conversation.id).project_branch_id is None
        assert db_session.get(Message, message.id).project_branch_id is None
    finally:
        pin_project_branch(None)
