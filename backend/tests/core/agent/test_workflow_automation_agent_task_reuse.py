"""Regenerating an agent step reuses its task instead of minting a duplicate.

A workflow edited many times could pass through every version
without ever staying live. Each regeneration created a new
uniquified agent task ("... (5)", "(6)", ... "(10)"), always draft. An
agent task is reused rather than duplicated, so every "fix this workflow"
round silently withdrew the operator's approval and reverted the automation to
draft.
"""

from __future__ import annotations

import pytest
from sqlmodel import Session, select

from backend.models.access.users import User
from backend.models.automation import WorkflowAgentTask
from backend.models.pipelines.schemas import ManagedPipelineDefinitionCreate
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines import create_pipeline_definition, definition_to_parts
from backend.tests.core.agent.workspace_build_tool_test_helpers import (
    make_tool,
    run_tool,
    seed_conversation,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("pipeline_actor_scope")]

_GOAL = "Qualify Wisconsin prospects and prepare founder decisions."


def _generate(tool, definition, *, goal_prompt: str) -> dict:
    payload = {
        "action": "generate_workflow",
        "definition_id": str(definition.id),
        "agent_nodes": [
            {
                "key": "qualify",
                "name": "Resolve, Qualify, and Prepare Founder Decisions",
                "goal_prompt": goal_prompt,
            }
        ],
    }
    return run_tool(
        tool,
        {
            "action": "invoke_control",
            "workspace_kind": "workflow_automation",
            "control_tool": "control_workflow_automation",
            "payload": payload,
        },
    )


def _setup(session_factory, db_session, project, admin_user):
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=ManagedPipelineDefinitionCreate(
            project_id=project.id,
            name="Daily Prospect Research",
            workspace_kind="workflow_automation",
        ),
        actor_id=admin_user.id,
    )
    db_session.commit()
    conv = seed_conversation(db_session, project, admin_user)
    tool = make_tool(
        session_factory=session_factory,
        conversation=conv,
        project=project,
        user=admin_user,
        active_workspace_id=str(definition.id),
        active_workspace_kind="workflow_automation",
    )
    return definition, tool


def _tasks(db_session, project) -> list[WorkflowAgentTask]:
    return list(
        db_session.exec(
            select(WorkflowAgentTask).where(WorkflowAgentTask.project_id == project.id)
        ).all()
    )


def test_regenerating_an_agent_step_reuses_its_task(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    definition, tool = _setup(session_factory, db_session, project, admin_user)

    first = _generate(tool, definition, goal_prompt=_GOAL)
    assert first.get("render_hint") != "workflow_automation_blocker", first
    db_session.expire_all()
    tasks = _tasks(db_session, project)
    assert len(tasks) == 1
    original_id = tasks[0].id

    # Ask for another (cosmetic) pass over the same step.
    second = _generate(tool, definition, goal_prompt=_GOAL)
    assert second.get("render_hint") != "workflow_automation_blocker", second
    db_session.expire_all()
    tasks = _tasks(db_session, project)

    # One task, same identity — no "(2)" duplicate.
    assert len(tasks) == 1
    assert tasks[0].id == original_id
    assert "(2)" not in tasks[0].name
    nodes, _ = definition_to_parts(db_session, definition)
    agent_nodes = [n for n in nodes if n.node_type == "agent_run"]
    assert len(agent_nodes) == 1
    assert str((agent_nodes[0].config or {}).get("agent_task_id")) == str(original_id)
