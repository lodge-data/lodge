"""Persist an exact reviewed outbound payload with immutable source evidence."""

from __future__ import annotations

import uuid
from typing import Any, Optional

from sqlmodel import Session, select

import backend.modules.managed_pipelines.graph.execution as _execution_graph
from backend.models.pipelines import (
    ManagedPipelineRun,
    ManagedPipelineRunNode,
    ManagedPipelineWritebackEffect,
)
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines.errors import ManagedPipelineValidationError
from backend.modules.managed_pipelines.runtime.writeback_delivery import effect_payload, email_spec


def _get_or_create_effect(
    session: Session,
    *,
    project: Project,
    definition_node: _execution_graph.ExecutionNode,
    run_node: ManagedPipelineRunNode,
    target_kind: str,
    target_id: Optional[uuid.UUID],
    artifact: Optional[dict[str, str]],
    rows: Optional[list[dict[str, Any]]],
    status: str,
    references: list[dict] | None = None,
) -> ManagedPipelineWritebackEffect:
    if artifact is None:
        key = f"{definition_node.node_key}::"
        artifact_kind: Optional[str] = None
        artifact_id: Optional[uuid.UUID] = None
    else:
        key = f"{definition_node.node_key}:{artifact['asset_kind']}:{artifact['asset_id']}"
        artifact_kind = artifact["asset_kind"]
        artifact_id = uuid.UUID(artifact["asset_id"])
    existing = session.scalars(
        select(ManagedPipelineWritebackEffect).where(
            ManagedPipelineWritebackEffect.run_node_id == run_node.id,
            ManagedPipelineWritebackEffect.effect_key == key,
            ManagedPipelineWritebackEffect.target_kind == target_kind,
            ManagedPipelineWritebackEffect.target_id == target_id,
        )
    ).first()
    if existing is not None:
        return existing
    payload = effect_payload(project=project, run_node=run_node, artifact=artifact)
    if references is not None:
        from backend.modules.managed_pipelines.runtime.outbound_access import SOURCE_REFS

        payload[SOURCE_REFS] = references
    if rows is not None:
        # Captured on the effect at queue time so approval reviews the
        # exact rows the notification will carry (alert channels post the
        # whole payload; email renders them into the body).
        payload["rows"] = rows
        payload["row_count"] = len(rows)
    if target_kind == "email":
        payload["email"] = email_spec(definition_node)
    if target_kind == "connector_write":
        from backend.modules.managed_pipelines.runtime.connector_writeback import (
            PAYLOAD_KEY,
            writeback_spec,
        )

        payload[PAYLOAD_KEY] = writeback_spec(
            definition_node.node_type, definition_node.config, rows, payload, project=project
        )
    from backend.modules.managed_pipelines.actor_access import run_actor
    from backend.modules.managed_pipelines.runtime.snapshot_access import capture_snapshot

    run = session.get(ManagedPipelineRun, run_node.run_id)
    if run is None:
        raise ManagedPipelineValidationError("Pipeline run is unavailable")
    payload = capture_snapshot(
        session,
        project,
        run_node,
        payload,
        actor_id=run_actor(session, project, run),
        sources=[ref for ref in references or [] if "snapshot" not in ref],
        parents=[ref for ref in references or [] if "snapshot" in ref],
        purpose="effect",
    )
    effect = ManagedPipelineWritebackEffect(
        tenant_id=project.tenant_id,
        run_id=run_node.run_id,
        run_node_id=run_node.id,
        definition_id=run_node.definition_id,
        project_id=project.id,
        effect_key=key,
        status=status,
        target_kind=target_kind,
        target_id=target_id,
        artifact_kind=artifact_kind,
        artifact_id=artifact_id,
        payload=payload,
    )
    session.add(effect)
    session.flush()
    return effect
