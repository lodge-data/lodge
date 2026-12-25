from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timezone

import pytest
from sqlmodel import Session

from backend.core.agent.workflow_automation.contract import (
    automation_builder_contract_prompt,
)
from backend.core.agent.workflow_automation.tool import (
    QueryWorkflowAutomationTool,
    WorkflowAutomationControlTool,
)
from backend.core.connectors.security.crypto import encrypt_credentials
from backend.models.access.users import User
from backend.models.automation import (
    AgentProjectAsset,
)
from backend.models.connectors.configs import ConnectorConfig
from backend.models.pipelines.runs import ManagedPipelineRun
from backend.models.pipelines.schemas import ManagedPipelineDefinitionCreate
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines import (
    archive_pipeline_definition,
    create_pipeline_definition,
)
from backend.tests.core.agent.workspace_build_tool_test_helpers import (
    auth_user,
    seed_conversation,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("pipeline_actor_scope")]


def _automation_definition_body(
    project: Project,
    *,
    name: str = "Blank",
    **kwargs,
) -> ManagedPipelineDefinitionCreate:
    return ManagedPipelineDefinitionCreate(
        project_id=project.id,
        name=name,
        workspace_kind="workflow_automation",
        **kwargs,
    )


def test_query_workflow_automation_lists_available_connectors(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
    coingecko_connector: ConnectorConfig,
) -> None:
    conv = seed_conversation(db_session, project, admin_user)
    db_session.add(
        AgentProjectAsset(
            project_id=project.id,
            conversation_id=conv.id,
            asset_kind="document",
            asset_id=uuid.uuid4(),
            display_name="Prior audit report.pdf",
            summary="Uploaded audit report template",
            metadata_json={"source": "research_composer_upload"},
            created_by=admin_user.id,
        )
    )
    db_session.add(
        ConnectorConfig(
            project_id=project.id,
            tenant_id=project.tenant_id,
            connector_type="coingecko",
            display_name="Disconnected feed",
            credentials_encrypted=encrypt_credentials({}),
            config_json={"coin_ids": ["dogecoin"]},
            status="disconnected",
        )
    )
    db_session.commit()
    tool = QueryWorkflowAutomationTool(
        session_factory,
        project.id,
        user=auth_user(admin_user),
        conversation_id=conv.id,
    )

    result = asyncio.run(tool.execute({}))

    assert len(result["available_connectors"]) == 1
    available = result["available_connectors"][0]
    assert available["id"] == str(coingecko_connector.id)
    assert available["connector_type"] == "coingecko"
    assert available["display_name"] == coingecko_connector.display_name
    assert available["status"] == "active"
    assert available["config"] == coingecko_connector.config_json
    assert available["features"]["trigger_modes"] == ["scheduled", "manual"]
    assert available["features"]["supports_incremental"] is True
    assert available["output_kinds"] == ["tables"]
    assert result["context_assets"][0]["display_name"] == "Prior audit report.pdf"
    assert "chat attachment" in result["context_assets"][0]["use_for"]
    assert "templates" in result["context_assets"][0]["use_for"]
    # The authoring contract is delivered in the system prompt, not in this
    # result: at ~16K characters it is twice the 8K per-tool-result budget,
    # so shipping it here truncated it (the agent received roughly the first
    # 8% of its own rules). Assert the rules still reach the agent, in the
    # channel that is never truncated.
    assert "automation_contract" not in result
    contract_prompt = automation_builder_contract_prompt()
    assert "operational rule" in contract_prompt.casefold()
    assert "matching available_connector_types entry exists" in contract_prompt
    assert "action=create_connector" in contract_prompt
    assert "Use context_assets from chat uploads" in contract_prompt
    assert "rows=[...]" in contract_prompt
    assert "content_base64" in contract_prompt
    assert "Read workflow inputs with inputs = context.get('inputs', [])" in contract_prompt
    assert "inputs is a list" in contract_prompt
    assert "def run(context):" in contract_prompt
    assert "return {'outputs':" in contract_prompt
    assert "pandas" in contract_prompt
    assert "python-docx" in contract_prompt
    assert "Do not fetch external data" in contract_prompt


def test_query_workflow_automation_exposes_connector_types_when_no_configs_exist(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    conv = seed_conversation(db_session, project, admin_user)
    tool = QueryWorkflowAutomationTool(
        session_factory,
        project.id,
        user=auth_user(admin_user),
        conversation_id=conv.id,
    )

    result = asyncio.run(tool.execute({}))

    assert result["available_connectors"] == []
    coingecko_type = next(
        item
        for item in result["available_connector_types"]
        if item["connector_type"] == "coingecko"
    )
    # Boolean capability flags are emitted only when true, so the whole
    # catalog fits the agent's tool-result budget; absent means false.
    assert coingecko_type.get("supports_oauth") is not True
    # A type that needs no secret lists its required field names; full JSON
    # Schemas are fetched per type via query_workflow_automation
    # connector_type=... so every registered type fits the agent's
    # tool-result budget.
    assert coingecko_type["config_required"] == ["coin_ids"]
    # Contract rules now arrive via the system prompt (never truncated).
    contract_prompt = automation_builder_contract_prompt()
    assert "action=create_connector" in contract_prompt
    assert "instead of returning a blocker" in contract_prompt
    assert "when_no_existing_config" in contract_prompt


def test_query_workflow_automation_excludes_normal_managed_pipelines(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    automation = create_pipeline_definition(
        db_session,
        project=project,
        body=_automation_definition_body(project, name="Pipeline"),
        actor_id=admin_user.id,
    )
    normal = create_pipeline_definition(
        db_session,
        project=project,
        body=ManagedPipelineDefinitionCreate(project_id=project.id, name="Normal pipeline"),
        actor_id=admin_user.id,
    )
    db_session.commit()
    tool = QueryWorkflowAutomationTool(session_factory, project.id, user=auth_user(admin_user))

    list_result = asyncio.run(tool.execute({}))
    detail_result = asyncio.run(tool.execute({"definition_id": str(normal.id)}))

    assert [item["id"] for item in list_result["workflows"]] == [str(automation.id)]
    assert detail_result["render_hint"] == "workflow_automation_blocker"
    assert detail_result["blocked"] is True
    assert detail_result["message"] == "Pipeline not found"


def test_query_workflow_automation_repairs_active_legacy_automation_tab(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    legacy = create_pipeline_definition(
        db_session,
        project=project,
        body=ManagedPipelineDefinitionCreate(
            project_id=project.id,
            name="Legacy pipeline tab",
        ),
        actor_id=admin_user.id,
    )
    db_session.commit()
    tool = QueryWorkflowAutomationTool(
        session_factory,
        project.id,
        user=auth_user(admin_user),
        fallback_workspace_id=str(legacy.id),
    )

    result = asyncio.run(tool.execute({}))

    assert result["render_hint"] == "workflow_automation"
    assert result["workflow"]["id"] == str(legacy.id)
    db_session.refresh(legacy)
    assert legacy.workspace_kind == "workflow_automation"


def test_query_workflow_automation_serializes_recent_runs(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    automation = create_pipeline_definition(
        db_session,
        project=project,
        body=_automation_definition_body(project, name="Pipeline"),
        actor_id=admin_user.id,
    )
    run = ManagedPipelineRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        definition_id=automation.id,
        definition_version=1,
        run_key=f"manual:{uuid.uuid4()}",
        status="succeeded",
        trigger_reason="manual",
        actor_id=admin_user.id,
    )
    db_session.add(run)
    db_session.commit()
    tool = QueryWorkflowAutomationTool(
        session_factory,
        project.id,
        user=auth_user(admin_user),
    )

    result = asyncio.run(tool.execute({"definition_id": str(automation.id)}))

    assert result["recent_runs"] == [
        {
            "id": str(run.id),
            "status": "succeeded",
            "trigger_id": None,
            "started_at": None,
            "completed_at": None,
            "terminal_error_summary": None,
        }
    ]


def test_control_workflow_automation_schema_exposes_boundary_node_shapes(
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    tool = WorkflowAutomationControlTool(
        session_factory,
        project.id,
        uuid.uuid4(),
        auth_user(admin_user),
    )

    schema = tool.schema()["parameters"]["properties"]

    assert "create_connector" in schema["action"]["enum"]
    assert schema["connector_type"]["type"] == "string"
    assert "instead of blocking or coding ingestion" in schema["connector_type"]["description"]
    assert "nodes" not in schema
    assert "trigger_type='stream'" in schema["triggers"]["description"]
    connector = schema["connector_nodes"]["items"]
    assert "action=create_connector first" in schema["connector_nodes"]["description"]
    assert connector["properties"]["node_type"]["enum"] == ["connector_sync"]
    assert connector["required"] == ["node_key", "node_type", "config"]
    assert {"string", "object"} == {
        option["type"] for option in connector["properties"]["dependencies"]["items"]["oneOf"]
    }
    analytics = schema["analytics_nodes"]["items"]
    assert "stream_analytics" in schema["analytics_nodes"]["description"]
    assert analytics["properties"]["node_type"]["enum"] == ["stream_analytics"]
    assert "z-score" in analytics["properties"]["config"]["description"]
    assert {"string", "object"} == {
        option["type"] for option in analytics["properties"]["dependencies"]["items"]["oneOf"]
    }
    operation = schema["functions"]["items"]
    operation_description = schema["functions"]["description"]
    assert "inputs = context.get('inputs', [])" in operation_description
    assert "inputs is a list" in operation_description
    assert "inputs.values()" in operation_description
    assert "never return a bare DataFrame" in operation_description
    assert "return {'outputs':" in operation_description
    assert "asset_kind': 'file'" in operation_description
    assert "content_base64" in operation_description
    assert "input_row_limit" not in operation["properties"]
    assert operation["properties"]["settings"]["type"] == "object"
    assert {"array", "object", "string"} == {
        option["type"] for option in operation["properties"]["input_schema"]["oneOf"]
    }
    assert {"array", "object", "string"} == {
        option["type"] for option in operation["properties"]["output_schema"]["oneOf"]
    }
    assert {"array", "string"} == {
        option["type"] for option in operation["properties"]["package_requirements"]["oneOf"]
    }
    writeback_types = schema["writeback_nodes"]["items"]["properties"]["node_type"]["enum"]
    assert "external_webhook" in writeback_types
    writeback_description = schema["writeback_nodes"]["description"]
    assert "Function-generated DataTables and files" in writeback_description
    assert "without a separate writeback node" in writeback_description
    writeback_config = schema["writeback_nodes"]["items"]["properties"]["config"]
    assert "file-type-specific nodes" in writeback_config["description"]
    writeback_dependencies = schema["writeback_nodes"]["items"]["properties"]["dependencies"]
    assert {"string", "object"} == {
        option["type"] for option in writeback_dependencies["items"]["oneOf"]
    }


def test_query_workflow_automation_requires_the_automation_capability(
    session_factory,
    project: Project,
    normal_user: User,
) -> None:
    tool = QueryWorkflowAutomationTool(session_factory, project.id, user=auth_user(normal_user))

    result = asyncio.run(tool.execute({}))

    assert "error" not in result
    assert result["render_hint"] == "workflow_automation_blocker"
    assert result["blocked"] is True
    # Pins the REASON, not just blocked=True. The wording no longer names a role,
    # because roles stopped being the unit of authority, and deliberately does not
    # name the capability either -- handing an agent the internal vocabulary is an
    # enumeration surface, which core/agent/project_capabilities.py states as the
    # contract for every agent refusal.
    assert result["message"] == "You do not have permission to query pipeline in this project"


def test_query_workflow_automation_retries_archived_id_against_live_fallback(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    """When the model passes an archived automation's id but the open tab is a
    different live automation, the query tool targets the live one instead of
    blocking on the deleted automation."""
    live = create_pipeline_definition(
        db_session,
        project=project,
        body=_automation_definition_body(project, name="Live outreach"),
        actor_id=admin_user.id,
    )
    archived = create_pipeline_definition(
        db_session,
        project=project,
        body=_automation_definition_body(project, name="Deleted outreach"),
        actor_id=admin_user.id,
    )
    archive_pipeline_definition(
        db_session,
        project=project,
        definition_id=archived.id,
        actor_id=admin_user.id,
        archived_at=datetime.now(timezone.utc),
    )
    db_session.commit()
    tool = QueryWorkflowAutomationTool(
        session_factory,
        project.id,
        user=auth_user(admin_user),
        fallback_workspace_id=str(live.id),
    )

    result = asyncio.run(tool.execute({"definition_id": str(archived.id)}))

    assert result["render_hint"] == "workflow_automation"
    assert result["workflow"]["id"] == str(live.id)


def test_query_workflow_automation_blocks_when_only_open_tab_is_archived(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    """When the only open tab's automation is archived, there is no live
    fallback to retry to, so the tool blocks cleanly instead of resurrecting it.
    Documents the single-tab mid-turn race limitation."""
    archived = create_pipeline_definition(
        db_session,
        project=project,
        body=_automation_definition_body(project, name="Only pipeline"),
        actor_id=admin_user.id,
    )
    archive_pipeline_definition(
        db_session,
        project=project,
        definition_id=archived.id,
        actor_id=admin_user.id,
        archived_at=datetime.now(timezone.utc),
    )
    db_session.commit()
    tool = QueryWorkflowAutomationTool(
        session_factory,
        project.id,
        user=auth_user(admin_user),
        fallback_workspace_id=str(archived.id),
    )

    result = asyncio.run(tool.execute({"definition_id": str(archived.id)}))

    assert result["render_hint"] == "workflow_automation_blocker"
    assert result["blocked"] is True
    assert result["message"] == "Pipeline not found"


def test_control_ensure_update_target_retries_archived_id_against_live_fallback(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    """_ensure_update_target returns the live fallback id when the passed id is
    archived, so generate_workflow updates the open automation instead of the
    deleted one. With no live fallback it blocks."""
    live = create_pipeline_definition(
        db_session,
        project=project,
        body=_automation_definition_body(project, name="Live outreach"),
        actor_id=admin_user.id,
    )
    archived = create_pipeline_definition(
        db_session,
        project=project,
        body=_automation_definition_body(project, name="Deleted outreach"),
        actor_id=admin_user.id,
    )
    archive_pipeline_definition(
        db_session,
        project=project,
        definition_id=archived.id,
        actor_id=admin_user.id,
        archived_at=datetime.now(timezone.utc),
    )
    db_session.commit()
    tool = WorkflowAutomationControlTool(
        session_factory,
        project.id,
        uuid.uuid4(),
        auth_user(admin_user),
        fallback_workspace_id=str(live.id),
    )

    resolved_id, blocker = tool._ensure_update_target(archived.id)

    assert blocker is None
    assert resolved_id == live.id

    only_tool = WorkflowAutomationControlTool(
        session_factory,
        project.id,
        uuid.uuid4(),
        auth_user(admin_user),
        fallback_workspace_id=str(archived.id),
    )
    _resolved_id, only_blocker = only_tool._ensure_update_target(archived.id)

    assert only_blocker is not None
    assert only_blocker["message"] == "Pipeline not found"


def test_query_workflow_automation_list_omits_archived_context_asset(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    """A generated-automation context asset whose definition is archived must not
    surface in the query tool's context_assets, so the agent does not keep
    reporting a deleted automation as still existing."""
    archived = create_pipeline_definition(
        db_session,
        project=project,
        body=_automation_definition_body(project, name="Deleted pipeline"),
        actor_id=admin_user.id,
    )
    conv = seed_conversation(db_session, project, admin_user)
    db_session.add(
        AgentProjectAsset(
            project_id=project.id,
            conversation_id=conv.id,
            asset_kind="workflow_automation",
            asset_id=archived.id,
            display_name="Deleted pipeline",
            summary="Agent-generated pipeline",
            metadata_json={"source": "agent_workflow_generation"},
            created_by=admin_user.id,
        )
    )
    archive_pipeline_definition(
        db_session,
        project=project,
        definition_id=archived.id,
        actor_id=admin_user.id,
        archived_at=datetime.now(timezone.utc),
    )
    db_session.commit()
    tool = QueryWorkflowAutomationTool(
        session_factory,
        project.id,
        user=auth_user(admin_user),
        conversation_id=conv.id,
    )

    result = asyncio.run(tool.execute({}))

    assert result["render_hint"] == "workflow_automation_list"
    assert result["workflows"] == []
    asset_ids = {asset["asset_id"] for asset in result["context_assets"]}
    assert str(archived.id) not in asset_ids
