from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.automation import WorkflowAgentTask
from backend.models.communications.conversations import Message
from backend.models.pipelines.schemas import (
    ManagedPipelineDefinitionCreate,
    ManagedPipelineTriggerSpec,
)
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines import create_pipeline_definition, definition_to_parts
from backend.tests.core.agent.workspace_build_tool_test_helpers import (
    make_tool,
    run_tool,
    seed_conversation,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("pipeline_actor_scope")]


def test_email_delivery_prompt_updates_manual_workflow_without_stream_contract(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=ManagedPipelineDefinitionCreate(
            project_id=project.id,
            name="Parish three-contact personalized email approval flow",
            workspace_kind="workflow_automation",
            triggers=[
                ManagedPipelineTriggerSpec(
                    trigger_key="manual",
                    trigger_type="manual",
                    display_name="Manual run",
                    config={},
                )
            ],
        ),
        actor_id=admin_user.id,
    )
    conversation = seed_conversation(db_session, project, admin_user)
    db_session.add(
        Message(
            tenant_id=project.tenant_id,
            conversation_id=conversation.id,
            role="user",
            content=(
                "Repair the existing email pipeline. After confirmed delivery, "
                "mark successful deliveries as sent and contacted. Run the same "
                "governed writes as a live run without sending a real email."
            ),
        )
    )
    db_session.commit()
    tool = make_tool(
        session_factory=session_factory,
        conversation=conversation,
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
                "definition_id": str(definition.id),
                "functions": [
                    {
                        "key": "record_delivery",
                        "name": "Record delivery",
                        "source_code": "def run(context):\n    return {'outputs': []}\n",
                    }
                ],
                "triggers": [
                    {
                        "trigger_key": "manual",
                        "trigger_type": "manual",
                        "display_name": "Manual run",
                        "config": {},
                    }
                ],
            },
        },
    )

    assert result.get("blocked") is not True, result
    assert result["managed_pipeline"]["definition_id"] == str(definition.id)
    nodes, triggers = definition_to_parts(db_session, definition)
    assert [node.node_type for node in nodes] == ["function_run"]
    assert {trigger.trigger_type for trigger in triggers} == {"manual"}


def test_agent_and_delivery_payload_are_not_rewritten_from_prompt_words(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=ManagedPipelineDefinitionCreate(
            project_id=project.id,
            name="Weekly audit email",
            workspace_kind="workflow_automation",
        ),
        actor_id=admin_user.id,
    )
    conversation = seed_conversation(db_session, project, admin_user)
    db_session.add(
        Message(
            tenant_id=project.tenant_id,
            conversation_id=conversation.id,
            role="user",
            content="Fill this workbook every Friday and email it to me.",
        )
    )
    db_session.commit()
    tool = make_tool(
        session_factory=session_factory,
        conversation=conversation,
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
                "definition_id": str(definition.id),
                "agent_nodes": [
                    {
                        "key": "draft_report",
                        "name": "Draft report",
                        "goal_prompt": "Use the attached workbook.",
                        "output_contract": {"asset_kind": "file"},
                    }
                ],
                "writeback_nodes": [
                    {
                        "node_key": "email_delivery",
                        "node_type": "notification",
                        "dependencies": ["draft_report"],
                        "config": {"subject": "Weekly audit report"},
                    }
                ],
            },
        },
    )

    task = db_session.get(
        WorkflowAgentTask,
        uuid.UUID(result["agent_tasks"][0]["id"]),
    )
    assert task is not None
    assert task.goal_prompt == "Use the attached workbook."
    assert task.output_contract["asset_kind"] == "file"
    nodes, _triggers = definition_to_parts(db_session, definition)
    nodes_by_key = {node.node_key: node for node in nodes}
    assert sum(node.node_type == "agent_run" for node in nodes) == 1
    notification = nodes_by_key["email_delivery"]
    assert notification.enabled is False
    assert notification.config["missing_config"] == "delivery_destination"


def test_create_new_explicitly_ignores_active_workflow(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    active = create_pipeline_definition(
        db_session,
        project=project,
        body=ManagedPipelineDefinitionCreate(
            project_id=project.id,
            name="Existing pipeline",
            workspace_kind="workflow_automation",
        ),
        actor_id=admin_user.id,
    )
    conversation = seed_conversation(db_session, project, admin_user)
    tool = make_tool(
        session_factory=session_factory,
        conversation=conversation,
        project=project,
        user=admin_user,
        active_workspace_id=str(active.id),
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
                "create_new": True,
                "name": "Separate pipeline",
                "functions": [
                    {
                        "key": "run_separate",
                        "name": "Run separate",
                        "source_code": "def run(context):\n    return {'outputs': []}\n",
                    }
                ],
            },
        },
    )

    assert result.get("blocked") is not True, result
    assert result["managed_pipeline"]["definition_id"] != str(active.id)
    assert result["managed_pipeline"]["name"] == "Separate pipeline"


def test_create_new_rejects_explicit_definition_id(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=ManagedPipelineDefinitionCreate(
            project_id=project.id,
            name="Existing pipeline",
            workspace_kind="workflow_automation",
        ),
        actor_id=admin_user.id,
    )
    conversation = seed_conversation(db_session, project, admin_user)
    tool = make_tool(
        session_factory=session_factory,
        conversation=conversation,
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
                "create_new": True,
                "definition_id": str(definition.id),
                "name": "Conflicting pipeline",
            },
        },
    )

    assert result["blocked"] is True
    assert "create_new=true cannot be combined" in result["message"]
