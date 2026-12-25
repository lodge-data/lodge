"""Agent-task referential readiness at run start.

Agent tasks used to be born ``draft`` and need an approval before they could
run. Project branches replaced that: an agent-authored task runs only inside
the branch it was authored in, and merging that branch is the sign-off. What
still has to hold is referential: a node pointing at a missing task must fail
loudly at run start, not mid-run.
"""

# ruff: noqa: F403,F405

from __future__ import annotations

import uuid

from backend.models.automation import WorkflowAgentTask
from backend.models.pipelines.definitions import ManagedPipelineDefinition
from backend.tests.api.pipelines.admin_managed_pipelines_helpers import *  # noqa: F403
from backend.tests.support.acting_person import acting_as

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def _agent_task(
    db_session: Session,
    project: Project,
    admin_user: User,
    *,
    name: str = "Research campaign inputs",
) -> WorkflowAgentTask:
    task = WorkflowAgentTask(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=name,
        goal_prompt="Research and prepare the campaign inputs for this run.",
        output_contract={"deliverable": name, "verification": "agent reports completion"},
        created_by=admin_user.id,
    )
    db_session.add(task)
    db_session.commit()
    db_session.refresh(task)
    return task


def _automation_with_agent_node(
    db_session: Session,
    project: Project,
    admin_user: User,
    task: WorkflowAgentTask,
) -> ManagedPipelineDefinition:
    with acting_as(admin_user, project.tenant_id):
        return _create_definition(db_session, project, admin_user, task)


def _create_definition(
    db_session: Session,
    project: Project,
    admin_user: User,
    task: WorkflowAgentTask,
) -> ManagedPipelineDefinition:
    return create_pipeline_definition(
        db_session,
        project=project,
        body=ManagedPipelineDefinitionCreate.model_validate(
            {
                "project_id": str(project.id),
                "name": f"Campaign automation {uuid.uuid4()}",
                "workspace_kind": "workflow_automation",
                "test_scenarios": [
                    {
                        "id": "campaign-inputs",
                        "name": "Campaign inputs are prepared",
                        "trigger_payload": {},
                        "assertions": [
                            {
                                "id": "agent-succeeded",
                                "label": "The agent step succeeded",
                                "node_key": "agent-research",
                                "metric": "status",
                                "operator": "equals",
                                "expected": "succeeded",
                            }
                        ],
                    }
                ],
                "nodes": [
                    {
                        "node_key": "agent-research",
                        "node_type": "agent_run",
                        "config": {"agent_task_id": str(task.id)},
                    }
                ],
            }
        ),
        actor_id=admin_user.id,
    )


def test_start_run_blocks_dangling_agent_task_reference(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    """A node pointing at a deleted/foreign agent task fails run start
    loudly, exactly like the operation walker - it must not vanish from
    the readiness scan and surface later as a mid-run dispatch error."""

    task = _agent_task(db_session, project, admin_user)
    definition = _automation_with_agent_node(db_session, project, admin_user, task)
    db_session.delete(task)
    db_session.commit()

    response = admin_client.post(
        f"/api/admin/pipelines/definitions/{definition.id}/runs",
        json={"run_key": f"manual:dangling-agent-task:{uuid.uuid4()}"},
    )

    assert response.status_code == 422, response.text
    assert response.json()["detail"] == ("agent_task_id references a missing agent task")
