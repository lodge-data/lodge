"""A stored pipeline run for tests that build an agent step's run node by hand."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlmodel import Session

from backend.models.access.users import User
from backend.models.pipelines import (
    ManagedPipelineDefinition,
    ManagedPipelineRun,
    ManagedPipelineRunNode,
)
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines.graph.execution import ExecutionNode
from backend.modules.managed_pipelines.runtime.snapshot_capture import (
    seal_node_inputs,
    seal_node_outputs,
)


def seed_pipeline_run(session: Session, project: Project, person: User) -> ManagedPipelineRun:
    """The run and pipeline that outputs are attributed to and read back through."""
    definition = ManagedPipelineDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        owner_id=person.id,
        name="Agent outreach",
        active_version=1,
    )
    session.add(definition)
    session.flush()
    run = ManagedPipelineRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        definition_id=definition.id,
        definition_version=1,
        run_key=f"manual:{uuid.uuid4()}",
        trigger_reason="manual",
        actor_id=person.id,
        status="running",
    )
    session.add(run)
    session.flush()
    return run


def _step(run_node: ManagedPipelineRunNode) -> ExecutionNode:
    return ExecutionNode(
        node_key=run_node.node_key,
        node_type=run_node.node_type,
        config={},
        dependencies=[],
        enabled=True,
    )


def start_agent_step(
    session: Session, project: Project, run_node: ManagedPipelineRunNode, *, started_at: datetime
) -> None:
    """Save the step and record what it read, as the engine does before work starts."""
    run_node.started_at = None
    session.add(run_node)
    session.flush()
    seal_node_inputs(
        session,
        project=project,
        definition_node=_step(run_node),
        run_node=run_node,
        run_nodes={run_node.node_key: run_node},
    )
    run_node.started_at = started_at
    session.add(run_node)
    session.flush()


def finish_agent_step(
    session: Session, project: Project, run_node: ManagedPipelineRunNode, assets: list[dict]
) -> None:
    """Record the step's outputs with their access evidence, as the engine does on success."""
    run_node.output_assets = assets
    run_node.status = "succeeded"
    seal_node_outputs(
        session,
        project=project,
        definition_node=_step(run_node),
        run_node=run_node,
        run_nodes={run_node.node_key: run_node},
    )
    session.flush()
