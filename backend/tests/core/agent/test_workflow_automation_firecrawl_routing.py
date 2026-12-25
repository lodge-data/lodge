"""Automation Builder integration coverage for Firecrawl extraction routing."""

from __future__ import annotations

import asyncio

import pytest
from sqlmodel import Session

from backend.core.agent.workflow_automation.contract import (
    automation_builder_contract_prompt,
)
from backend.core.agent.workflow_automation.tool import QueryWorkflowAutomationTool
from backend.core.connectors.security.crypto import encrypt_credentials
from backend.models.access.users import User
from backend.models.connectors.configs import ConnectorConfig
from backend.models.pipelines.schemas import ManagedPipelineDefinitionCreate
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines import create_pipeline_definition, definition_to_parts
from backend.tests.core.agent.workspace_build_tool_test_helpers import (
    auth_user,
    make_tool,
    run_tool,
    seed_conversation,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("pipeline_actor_scope")]


def _automation_definition_body(project: Project) -> ManagedPipelineDefinitionCreate:
    return ManagedPipelineDefinitionCreate(
        project_id=project.id,
        name="Blank",
        workspace_kind="workflow_automation",
    )


def _self_hosted_extract_connector(project: Project, *, display_name: str) -> ConnectorConfig:
    return ConnectorConfig(
        project_id=project.id,
        tenant_id=project.tenant_id,
        connector_type="firecrawl",
        display_name=display_name,
        credentials_encrypted=encrypt_credentials({}),
        config_json={
            "operation": "extract",
            "api_base_url": "http://firecrawl:3002",
            "self_hosted_native_extraction_enabled": False,
        },
        status="active",
    )


def test_query_routes_self_hosted_firecrawl_extraction_to_agent(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LODGE_FIRECRAWL_ENABLED", "true")
    connector = _self_hosted_extract_connector(project, display_name="Roster extraction")
    db_session.add(connector)
    db_session.commit()
    tool = QueryWorkflowAutomationTool(
        session_factory,
        project.id,
        user=auth_user(admin_user),
    )

    result = asyncio.run(tool.execute({}))

    available = result["available_connectors"][0]
    capability = available["execution_capabilities"]["structured_extraction"]
    assert capability == {
        "native_connector_available": False,
        "agent_tool": "firecrawl_extract",
        "agent_tool_available": True,
        "recommended_execution": "agent_task",
        "reason": (
            "This Firecrawl connector cannot run provider-backed structured output. "
            "Use a build-mode agent task that checkpoints each firecrawl_extract "
            "source chunk, validates the checkpointed records, and pages every "
            "validated record."
        ),
    }
    contract_prompt = automation_builder_contract_prompt()
    assert "recommended_execution='agent_task'" in contract_prompt
    assert "replace it with the agent node under the same node_key" in contract_prompt


def test_generate_workflow_rejects_unavailable_native_firecrawl_extract(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LODGE_FIRECRAWL_ENABLED", "true")
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=_automation_definition_body(project),
        actor_id=admin_user.id,
    )
    connector = _self_hosted_extract_connector(
        project,
        display_name="Unavailable native extraction",
    )
    db_session.add(connector)
    db_session.commit()
    tool = make_tool(
        session_factory=session_factory,
        conversation=seed_conversation(db_session, project, admin_user),
        project=project,
        user=admin_user,
        active_workspace_id=str(definition.id),
        active_workspace_kind="workflow_automation",
    )

    result = run_tool(
        tool,
        {
            "action": "invoke_control",
            "workspace_kind": "workflow_automation",
            "control_tool": "control_workflow_automation",
            "payload": {
                "action": "generate_workflow",
                "connector_nodes": [
                    {
                        "node_key": "extract_roster",
                        "node_type": "connector_sync",
                        "config": {"connector_id": str(connector.id)},
                    }
                ],
            },
        },
    )

    assert result["render_hint"] == "workflow_automation_blocker"
    assert (
        "Replace this connector_sync step with a build-mode agent_nodes step" in result["message"]
    )
    assert "firecrawl_extract" in result["message"]
    nodes, _triggers = definition_to_parts(db_session, definition)
    assert nodes == []
