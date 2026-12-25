from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session, select

from backend.core.agent.workflow_automation.tool import QueryWorkflowAutomationTool
from backend.models.access.users import User
from backend.models.automation import WorkflowAgentTask
from backend.models.communications.conversations import Conversation
from backend.models.pipelines.schemas import (
    ManagedPipelineDefinitionCreate,
    ManagedPipelineNodeSpec,
)
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines import create_pipeline_definition, definition_to_parts
from backend.tests.core.agent.workspace_build_tool_test_helpers import (
    make_tool,
    run_tool,
    seed_conversation,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("pipeline_actor_scope")]


def _agent_task(db_session: Session, project: Project, admin_user: User) -> WorkflowAgentTask:
    task = WorkflowAgentTask(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Find contacts and personalize Northstar Logistics onboarding email template",
        status="draft",
        goal_prompt="Preserve the exact Northstar Logistics quarterly onboarding template.",
        created_by=admin_user.id,
    )
    db_session.add(task)
    db_session.commit()
    db_session.refresh(task)
    return task


def _definition_with_agent_node(
    db_session: Session,
    *,
    project: Project,
    admin_user: User,
    task: WorkflowAgentTask,
):
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=ManagedPipelineDefinitionCreate(
            project_id=project.id,
            name="Emails",
            workspace_kind="workflow_automation",
            nodes=[
                ManagedPipelineNodeSpec(
                    node_key="agent_task",
                    node_type="agent_run",
                    display_name="Find contacts",
                    config={
                        "agent_task_id": str(task.id),
                        "settings": {},
                        "published_only": False,
                    },
                    enabled=True,
                )
            ],
        ),
        actor_id=admin_user.id,
    )
    db_session.commit()
    return definition


def _tool(
    session_factory,
    *,
    conversation: Conversation,
    project: Project,
    admin_user: User,
    definition_id: uuid.UUID,
) -> QueryWorkflowAutomationTool:
    return make_tool(
        session_factory=session_factory,
        conversation=conversation,
        project=project,
        user=admin_user,
        active_workspace_id=str(definition_id),
        active_workspace_kind="workflow_automation",
    )


def _replacement_payload(definition_id: uuid.UUID) -> dict:
    payload = {
        "action": "generate_workflow",
        "definition_id": str(definition_id),
        "agent_nodes": [
            {
                "key": "agent_task",
                "node_key": "agent_task",
                "name": "Find contacts",
                "goal_prompt": "Short replacement prompt without the operator's template.",
            }
        ],
    }
    return payload


def test_existing_agent_task_prompt_replacement_rewrites_the_task_in_place(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    task = _agent_task(db_session, project, admin_user)
    definition = _definition_with_agent_node(
        db_session, project=project, admin_user=admin_user, task=task
    )
    conversation = seed_conversation(db_session, project, admin_user)
    tool = _tool(
        session_factory,
        conversation=conversation,
        project=project,
        admin_user=admin_user,
        definition_id=definition.id,
    )

    result = run_tool(
        tool,
        {
            "action": "invoke_control",
            "workspace_kind": "workflow_automation",
            "control_tool": "control_workflow_automation",
            "payload": _replacement_payload(definition.id),
        },
    )

    assert result["render_hint"] == "pipeline_generated_workflow", result
    nodes, _triggers = definition_to_parts(db_session, definition)
    bound_task_id = uuid.UUID(nodes[0].config["agent_task_id"])
    # A replacement rewrites the step's existing task in place. It
    # used to mint a second, uniquified task instead, which piled up "(2)",
    # "(3)", ... records and — because every new task is draft — silently
    # withdrew the operator's activation on each regeneration.
    assert bound_task_id == task.id
    db_session.expire_all()
    updated_task = db_session.get(WorkflowAgentTask, bound_task_id)
    assert updated_task is not None
    assert updated_task.goal_prompt == ("Short replacement prompt without the operator's template.")
    duplicates = list(
        db_session.exec(
            select(WorkflowAgentTask).where(WorkflowAgentTask.project_id == project.id)
        ).all()
    )
    assert len(duplicates) == 1
