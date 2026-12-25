"""Retain input floors at an actual artifact producer, before its first commit."""

from __future__ import annotations

import uuid

from sqlalchemy import text
from sqlmodel import Session

from backend.models.pipelines import ManagedPipelineRun, ManagedPipelineRunNode
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines.actor_access import run_actor
from backend.modules.managed_pipelines.errors import ManagedPipelineValidationError
from backend.modules.managed_pipelines.runtime.snapshot_access import capture_snapshot
from backend.modules.managed_pipelines.runtime.snapshot_capture import input_snapshot


def protect_produced_artifact(
    session: Session,
    project: Project,
    node: ManagedPipelineRunNode,
    asset: dict,
    *,
    written: bool = False,
) -> None:
    """Call only after creation, never when discovering arbitrary output references."""
    if asset.get("asset_kind") not in {"file", "document", "datatable", "document_workspace"}:
        return
    run = session.get(ManagedPipelineRun, node.run_id)
    if run is None:
        raise ManagedPipelineValidationError("The artifact's producing run is unavailable")
    actor = run_actor(session, project, run)
    from backend.core.agent.pipeline_read_evidence import publish_pending

    publish_pending(session)
    parent = input_snapshot(session, project, node, actor)
    if parent is None:
        raise ManagedPipelineValidationError(
            "The producing step has no saved input access evidence. Rerun it."
        )
    capture_snapshot(
        session,
        project,
        node,
        asset,
        actor_id=actor,
        sources=[],
        parents=[parent],
        target={
            "asset_kind": asset["asset_kind"],
            "asset_id": asset["asset_id"],
            "mode": "write" if written else "create",
        },
    )


def protect_conversation_artifact(
    session: Session,
    project: Project,
    conversation: uuid.UUID,
    kind: str,
    asset_id: uuid.UUID,
    *,
    written: bool = False,
):
    """An actual content writer resolves its persisted pipeline invocation."""
    nodes = session.scalars(
        text(
            "SELECT id FROM managed_pipeline_run_nodes WHERE project_id=:p AND tenant_id=:t "
            "AND node_type='agent_run' AND status='running' AND counts->>'conversation_id'=:c"
        ),
        {"p": project.id, "t": project.tenant_id, "c": str(conversation)},
    ).all()
    if not nodes:
        return
    if len(nodes) != 1:
        raise ManagedPipelineValidationError("The file's producing pipeline step is ambiguous")
    node = session.get(ManagedPipelineRunNode, nodes[0])
    if node is None:
        raise ManagedPipelineValidationError("The producing pipeline step is unavailable")
    from backend.modules.managed_pipelines.runs.finalization import (
        record_workflow_output_lineage_edge,
        stamp_run_node_locator_fields,
    )

    run = session.get(ManagedPipelineRun, node.run_id)
    if run is None:
        raise ManagedPipelineValidationError("The producing pipeline run is unavailable")
    asset = {"asset_kind": kind, "asset_id": str(asset_id)}
    record_workflow_output_lineage_edge(session, run, stamp_run_node_locator_fields(asset, node))
    protect_produced_artifact(session, project, node, asset, written=written)
