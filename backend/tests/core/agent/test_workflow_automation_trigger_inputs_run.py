"""The agent starts a webhook-triggered workflow with typed trigger inputs.

It must take the same path the "Run with inputs" form and the signed webhook
take: the inputs are validated against the trigger's payload_schema, recorded
as a delivery, and reach ``$trigger`` bindings through the run's fingerprints.
"""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.core.agent.workflow_automation.tool import WorkflowAutomationControlTool
from backend.models.access.users import User
from backend.models.pipelines import ManagedPipelineRun
from backend.models.pipelines.schemas import (
    ManagedPipelineDefinitionCreate,
    ManagedPipelineNodeSpec,
    ManagedPipelineTriggerSpec,
)
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines import create_pipeline_definition
from backend.modules.managed_pipelines.external_triggers import external_delivery
from backend.tests.core.agent.workspace_build_tool_test_helpers import auth_user

pytestmark = [
    pytest.mark.integration,
    pytest.mark.usefixtures("async_redis", "pipeline_actor_scope"),
]

TRUCK_ID = "a0000149-0000-4000-9000-000000000149"


def _definition(db_session: Session, project: Project):
    return create_pipeline_definition(
        db_session,
        project=project,
        body=ManagedPipelineDefinitionCreate(
            project_id=project.id,
            name="Breakdown intake",
            workspace_kind="workflow_automation",
            nodes=[
                ManagedPipelineNodeSpec(
                    node_key="find_routes",
                    node_type="ontology_query",
                    config={
                        "entity_types": ["route"],
                        "linked_to": {
                            "target_entity_id": {"$trigger": "truck_id"},
                            "direction": "either",
                        },
                    },
                    enabled=True,
                )
            ],
            triggers=[
                ManagedPipelineTriggerSpec(
                    trigger_key="breakdown",
                    trigger_type="webhook",
                    display_name="Breakdown",
                    config={
                        "payload_schema": {
                            "type": "object",
                            "properties": {"truck_id": {"type": "string"}},
                            "required": ["truck_id"],
                        },
                        "test_payload": {"truck_id": TRUCK_ID},
                    },
                )
            ],
        ),
        actor_id=None,
    )


def _tool(session_factory, project: Project, admin_user: User) -> WorkflowAutomationControlTool:
    return WorkflowAutomationControlTool(
        session_factory, project.id, uuid.uuid4(), auth_user(admin_user)
    )


@pytest.mark.asyncio
async def test_agent_run_with_trigger_inputs_starts_the_webhook_run(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    definition = _definition(db_session, project)

    result = await _tool(session_factory, project, admin_user).execute(
        {
            "action": "run",
            "definition_id": str(definition.id),
            "trigger_inputs": {"truck_id": TRUCK_ID},
        }
    )

    assert result.get("blocked") is not True, result
    run = db_session.get(ManagedPipelineRun, uuid.UUID(result["run"]["id"]))
    assert run is not None
    assert run.trigger_reason == "webhook"
    assert run.actor_id == admin_user.id
    assert run.input_fingerprints["external_trigger_payload"] == {"truck_id": TRUCK_ID}
    event_id = run.input_fingerprints["external_trigger_event_id"]
    delivery = external_delivery(db_session, run.trigger_id, event_id)
    assert delivery is not None and delivery.run_id == run.id


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("extra", "message"),
    [
        ({"trigger_inputs": {}}, "missing required field 'truck_id'"),
        ({"trigger_inputs": {"truck_id": TRUCK_ID, "x": 1}}, "unknown field 'x'"),
        ({"trigger_inputs": {"truck_id": TRUCK_ID}, "trigger_key": "nope"}, "No enabled webhook"),
        (
            {"trigger_inputs": {"truck_id": TRUCK_ID}, "test_case_id": "sample"},
            "cannot be combined",
        ),
        ({"trigger_inputs": "truck"}, "must be an object"),
    ],
)
async def test_agent_trigger_inputs_are_validated_by_name(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
    extra: dict,
    message: str,
) -> None:
    definition = _definition(db_session, project)

    result = await _tool(session_factory, project, admin_user).execute(
        {"action": "run", "definition_id": str(definition.id), **extra}
    )

    assert result["blocked"] is True
    assert message in result["message"]
