"""The agent must be able to rerun one repaired step, not the whole workflow.

Without this the repair loop re-executes every upstream step on each attempt,
so a fix to a downstream step keeps paying for a slow ``agent_run`` node it
never touched.
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.automation import WorkflowAgentTask
from backend.models.pipelines import ManagedPipelineRunStatus
from backend.models.pipelines.schemas import (
    ManagedPipelineDefinitionCreate,
    ManagedPipelineDependencySpec,
    ManagedPipelineNodeSpec,
)
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines import create_pipeline_definition
from backend.modules.managed_pipelines.runs.records import (
    create_pipeline_run_record,
    run_nodes_for_run,
)
from backend.tests.core.agent.workspace_build_tool_test_helpers import (
    run_tool,
)

pytestmark = pytest.mark.integration


def _agent_task(db_session: Session, project: Project, admin_user: User) -> WorkflowAgentTask:
    task = WorkflowAgentTask(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Qualify and prepare decisions",
        goal_prompt="Qualify the packets and prepare decisions.",
        created_by=admin_user.id,
    )
    db_session.add(task)
    db_session.commit()
    db_session.refresh(task)
    return task


def _definition(db_session: Session, project: Project, agent_task_id: str):
    return create_pipeline_definition(
        db_session,
        project=project,
        body=ManagedPipelineDefinitionCreate(
            project_id=project.id,
            name="Scoped rerun",
            workspace_kind="workflow_automation",
            nodes=[
                ManagedPipelineNodeSpec(
                    node_key="agent_step",
                    node_type="agent_run",
                    config={"agent_task_id": agent_task_id},
                    enabled=True,
                ),
                ManagedPipelineNodeSpec(
                    node_key="submit",
                    node_type="operation_report",
                    config={"limit": 10},
                    enabled=True,
                    dependencies=[ManagedPipelineDependencySpec(node_key="agent_step")],
                ),
            ],
            triggers=[],
        ),
        actor_id=None,
    )


def _succeed_agent_step(db_session: Session, definition) -> None:
    prior = create_pipeline_run_record(
        db_session,
        definition=definition,
        run_key="manual:prior-full-run",
        trigger_reason="manual",
    )
    now = datetime.now(timezone.utc)
    for node in run_nodes_for_run(db_session, prior.id):
        if node.node_key == "agent_step":
            node.status = ManagedPipelineRunStatus.SUCCEEDED.value
            node.completed_at = now
            node.output_assets = [
                {
                    "asset_kind": "primitive_asset_bundle",
                    "role": "ontology_entities",
                    "rows": [{"entity_id": "prior-output"}],
                }
            ]
            db_session.add(node)
    prior.status = ManagedPipelineRunStatus.SUCCEEDED.value
    prior.completed_at = now
    db_session.add(prior)
    db_session.commit()


def _run_action(tool, definition, payload_extra: dict) -> dict:
    return run_tool(
        tool,
        {
            "action": "invoke_control",
            "workspace_kind": "workflow_automation",
            "control_tool": "control_workflow_automation",
            "payload": {
                "action": "run",
                "definition_id": str(definition.id),
                **payload_extra,
            },
        },
    )





