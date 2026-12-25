"""The agent must be able to switch an automation on and prove it with a scenario.

Both halves were reachable over HTTP but unreachable from the agent, so an
agent that attached a schedule could see ``triggers_enabled=false`` in its own
tool result and had no verb to fix it, and an agent told to author a
``test_scenarios`` entry could never execute one.
"""

from __future__ import annotations

from typing import Any

import pytest
from sqlmodel import Session

from backend.models.pipelines.schemas import (
    ManagedPipelineDefinitionCreate,
    ManagedPipelineNodeSpec,
    ManagedPipelineTriggerSpec,
)
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines import create_pipeline_definition
from backend.tests.core.agent.workspace_build_tool_test_helpers import (
    make_tool,
    run_tool,
    seed_conversation,
)

pytestmark = pytest.mark.integration

SCENARIO_ID = "nightly-smoke"


def _scenario() -> dict[str, Any]:
    return {
        "id": SCENARIO_ID,
        "name": "Nightly smoke",
        "trigger_payload": {"source": "unit-test"},
        "node_fixtures": {"report": {"rows": [{"account": "acme"}]}},
        "assertions": [
            {
                "id": "a1",
                "label": "report produced a row",
                "node_key": "report",
                "metric": "row_count",
                "operator": "at_least",
                "expected": 1,
            }
        ],
    }


def _definition(
    db_session: Session,
    project: Project,
    *,
    scenarios: list[dict[str, Any]] | None = None,
    triggers: list[ManagedPipelineTriggerSpec] | None = None,
):
    return create_pipeline_definition(
        db_session,
        project=project,
        body=ManagedPipelineDefinitionCreate(
            project_id=project.id,
            name="Enable and verify",
            workspace_kind="workflow_automation",
            nodes=[
                ManagedPipelineNodeSpec(
                    node_key="report",
                    node_type="operation_report",
                    config={"limit": 10},
                    enabled=True,
                ),
            ],
            triggers=triggers or [],
            test_scenarios=scenarios or [],
            triggers_enabled=False,
        ),
        actor_id=None,
    )


def _tool(session_factory, db_session, project, admin_user):
    conv = seed_conversation(db_session, project, admin_user)
    return make_tool(
        session_factory=session_factory,
        conversation=conv,
        project=project,
        user=admin_user,
        active_workspace_kind="workflow_automation",
    )


def _control(tool, definition, payload_extra: dict[str, Any]) -> dict[str, Any]:
    return run_tool(
        tool,
        {
            "action": "invoke_control",
            "workspace_kind": "workflow_automation",
            "control_tool": "control_workflow_automation",
            "payload": {
                "definition_id": str(definition.id),
                **payload_extra,
            },
        },
    )








