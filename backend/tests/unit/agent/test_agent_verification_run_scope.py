"""The agent's post-edit verification run must not re-pay for untouched steps.

An agent repairing one step resends the whole graph. If verification re-runs
everything, a one-line fix downstream of a slow ``agent_run`` node costs that
agent run again on every iteration, which is what makes debugging a failing
downstream step take forever.
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from sqlmodel import Session

from backend.core.agent.workflow_automation.generation_verification_scope import (
    changed_node_keys,
    node_execution_fingerprints,
)
from backend.models.pipelines import ManagedPipelineRunStatus
from backend.models.pipelines.schemas import (
    ManagedPipelineDefinitionCreate,
    ManagedPipelineDefinitionUpdate,
    ManagedPipelineDependencySpec,
    ManagedPipelineNodeSpec,
)
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines.definitions.service import (
    create_pipeline_definition,
    update_pipeline_definition,
)
from backend.modules.managed_pipelines.definitions.state import definition_nodes
from backend.modules.managed_pipelines.runs.records import (
    create_pipeline_run_record,
    run_nodes_for_run,
)

pytestmark = pytest.mark.unit

_AGENT_TASK_ID = "8f1c3d20-0000-4000-8000-00000000a9e1"


def _specs() -> list[ManagedPipelineNodeSpec]:
    """agent -> report -> submit, the shape where the scope matters."""
    return [
        ManagedPipelineNodeSpec(
            node_key="agent_step",
            node_type="agent_run",
            config={"agent_task_id": _AGENT_TASK_ID},
            enabled=True,
        ),
        ManagedPipelineNodeSpec(
            node_key="report",
            node_type="operation_report",
            config={"limit": 10},
            enabled=True,
            dependencies=[ManagedPipelineDependencySpec(node_key="agent_step")],
        ),
        ManagedPipelineNodeSpec(
            node_key="submit",
            node_type="operation_report",
            config={"limit": 10},
            enabled=True,
            dependencies=[ManagedPipelineDependencySpec(node_key="report")],
        ),
    ]


def _definition(db_session: Session, project: Project):
    return create_pipeline_definition(
        db_session,
        project=project,
        body=ManagedPipelineDefinitionCreate(
            project_id=project.id,
            name="agent chain",
            workspace_kind="workflow_automation",
            nodes=_specs(),
            triggers=[],
        ),
        actor_id=None,
    )


def _succeed(db_session: Session, definition, node_keys: set[str], *, run_key: str) -> None:
    prior = create_pipeline_run_record(
        db_session,
        definition=definition,
        run_key=run_key,
        trigger_reason="manual",
    )
    now = datetime.now(timezone.utc)
    for node in run_nodes_for_run(db_session, prior.id):
        if node.node_key in node_keys:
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


def _apply_update(
    db_session: Session,
    project: Project,
    definition,
    nodes: list[ManagedPipelineNodeSpec],
) -> set[str]:
    """Run a real definition update and report what it changed.

    Goes through update_pipeline_definition so the comparison sees whatever
    normalization does on save, which is the point of diffing stored rows
    rather than the agent's raw payload.
    """
    before = node_execution_fingerprints(definition_nodes(db_session, definition.id))
    update_pipeline_definition(
        db_session,
        project=project,
        definition_id=definition.id,
        body=ManagedPipelineDefinitionUpdate(nodes=nodes),
        actor_id=None,
    )
    return changed_node_keys(before, definition_nodes(db_session, definition.id))
