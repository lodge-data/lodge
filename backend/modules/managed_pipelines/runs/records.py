"""Managed-pipeline run-record creation and lookup."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import datetime, timezone
from typing import Any, Optional

from sqlmodel import Session, col, select

from backend.core.auth.api_key_origin import origin_of
from backend.core.ontology.branch_scope import allow_explicit_branch_target
from backend.core.ontology.branch_visibility import owned_by_clause
from backend.models.pipelines import (
    ManagedPipelineDefinition,
    ManagedPipelineDefinitionVersion,
    ManagedPipelineRun,
    ManagedPipelineRunNode,
    ManagedPipelineRunStatus,
    ManagedPipelineTrigger,
)
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines.definitions.state import definition_nodes
from backend.modules.managed_pipelines.errors import (
    ManagedPipelineNotFoundError,
    ManagedPipelineValidationError,
)
from backend.modules.managed_pipelines.runs.reused_outputs import (
    prepare_reused_output_assets,
)
from backend.modules.managed_pipelines.runs.scope import run_scope_for_nodes
from backend.modules.managed_pipelines.runs.state import OUTSIDE_PARTIAL_SCOPE
from backend.modules.managed_pipelines.validation.refs import tenant_matches


def _execution_origin(
    session: Session,
    definition: ManagedPipelineDefinition,
    nodes: Sequence[Any],
    trigger_id: Optional[uuid.UUID],
) -> list[str]:
    """API keys that authored the automation, its active version, steps or trigger."""

    version = session.exec(
        select(ManagedPipelineDefinitionVersion)
        .where(ManagedPipelineDefinitionVersion.definition_id == definition.id)
        .where(ManagedPipelineDefinitionVersion.version == definition.active_version)
    ).first()
    trigger = session.get(ManagedPipelineTrigger, trigger_id) if trigger_id is not None else None
    return origin_of(definition, version, trigger, *nodes)


def create_pipeline_run_record(
    session: Session,
    *,
    definition: ManagedPipelineDefinition,
    run_key: str,
    trigger_reason: str,
    actor_id: Optional[uuid.UUID] = None,
    service_identity: Optional[str] = None,
    trigger_id: Optional[uuid.UUID] = None,
    project_branch_id: Optional[uuid.UUID] = None,
    input_fingerprints: Optional[dict[str, Any]] = None,
    target_node_keys: Optional[Sequence[str]] = None,
    start_node_keys: Optional[Sequence[str]] = None,
    include_downstream: bool = False,
    status: str = ManagedPipelineRunStatus.PENDING.value,
) -> ManagedPipelineRun:
    """Create or return an existing run record for ``run_key``."""

    existing = session.exec(
        select(ManagedPipelineRun)
        .where(ManagedPipelineRun.tenant_id == definition.tenant_id)
        .where(ManagedPipelineRun.project_id == definition.project_id)
        .where(owned_by_clause(ManagedPipelineRun, project_branch_id))
        .where(ManagedPipelineRun.run_key == run_key)
    ).first()
    if existing is not None:
        return existing
    if status not in {item.value for item in ManagedPipelineRunStatus}:
        raise ManagedPipelineValidationError("invalid run status")
    stored_definition_nodes = definition_nodes(session, definition.id)
    run_scope = run_scope_for_nodes(
        session,
        definition=definition,
        nodes=stored_definition_nodes,
        target_node_keys=target_node_keys or [],
        start_node_keys=start_node_keys or [],
        include_downstream=include_downstream,
    )
    next_input_fingerprints = dict(input_fingerprints or {})
    if run_scope.target_nodes:
        next_input_fingerprints["target_node_keys"] = sorted(run_scope.target_nodes)
        next_input_fingerprints["run_scope"] = "partial"
        next_input_fingerprints["run_mode"] = "run_to_node"
    if run_scope.start_nodes:
        next_input_fingerprints["start_node_keys"] = sorted(run_scope.start_nodes)
        next_input_fingerprints["run_scope"] = "start_from_node"
    run = ManagedPipelineRun(
        # The keys that wrote what this run executes; the listener adds the key
        # that started it, when one did.
        origin_api_key_ids=_execution_origin(
            session, definition, stored_definition_nodes, trigger_id
        ),
        tenant_id=definition.tenant_id,
        definition_id=definition.id,
        project_id=definition.project_id,
        trigger_id=trigger_id,
        project_branch_id=project_branch_id,
        run_key=run_key,
        definition_version=definition.active_version,
        trigger_reason=trigger_reason,
        status=status,
        actor_id=actor_id,
        service_identity=service_identity,
        input_fingerprints=next_input_fingerprints,
    )
    if project_branch_id is None:
        session.add(run)
        session.flush()
    else:
        with allow_explicit_branch_target(session, project_branch_id):
            session.add(run)
            session.flush()
    now = datetime.now(timezone.utc)
    for node in stored_definition_nodes:
        reused = run_scope.reused_outputs_by_key.get(node.node_key)
        in_scope = node.node_key in run_scope.runnable_node_keys
        if reused is not None:
            node_status = ManagedPipelineRunStatus.SUCCEEDED.value
            skipped_reason = None
            completed_at: datetime | None = now
            input_fingerprints_for_node = {
                "run_scope": "start_from_node",
                "reused_from_run_id": str(reused.run_id),
                "reused_from_run_node_id": str(reused.id),
            }
            output_assets = prepare_reused_output_assets(session, reused, run, now=now)
            counts = dict(reused.counts or {})
            counts.update(
                {
                    "phase": "reused_output",
                    "phase_label": "Reused prior output",
                    "reused_from_run_id": str(reused.run_id),
                }
            )
        else:
            node_status = (
                ManagedPipelineRunStatus.PENDING.value
                if in_scope
                else ManagedPipelineRunStatus.SKIPPED.value
            )
            skipped_reason = None if in_scope else OUTSIDE_PARTIAL_SCOPE
            completed_at = None if in_scope else now
            input_fingerprints_for_node = {}
            output_assets = []
            counts = {}
        session.add(
            ManagedPipelineRunNode(
                tenant_id=definition.tenant_id,
                run_id=run.id,
                definition_id=definition.id,
                node_id=node.id,
                project_id=definition.project_id,
                node_key=node.node_key,
                node_type=node.node_type,
                status=node_status,
                input_fingerprints=input_fingerprints_for_node,
                output_assets=output_assets,
                counts=counts,
                skipped_reason=skipped_reason,
                started_at=now if reused is not None else None,
                completed_at=completed_at,
            )
        )
    session.flush()
    return run


def get_pipeline_run(
    session: Session,
    *,
    project: Project,
    run_id: uuid.UUID,
) -> ManagedPipelineRun:
    run = session.get(ManagedPipelineRun, run_id)
    if run is None or run.project_id != project.id or not tenant_matches(run.tenant_id, project):
        raise ManagedPipelineNotFoundError("pipeline run not found")
    return run


def list_pipeline_runs(
    session: Session,
    *,
    project: Project,
    definition_id: Optional[uuid.UUID] = None,
    project_branch_id: Optional[uuid.UUID] = None,
    filter_by_environment: bool = False,
    limit: int = 50,
) -> list[ManagedPipelineRun]:
    stmt = (
        select(ManagedPipelineRun)
        .where(ManagedPipelineRun.project_id == project.id)
        .where(ManagedPipelineRun.tenant_id == project.tenant_id)
        .order_by(col(ManagedPipelineRun.created_at).desc())
        .limit(limit)
    )
    if definition_id is not None:
        stmt = stmt.where(ManagedPipelineRun.definition_id == definition_id)
    if filter_by_environment:
        stmt = stmt.where(owned_by_clause(ManagedPipelineRun, project_branch_id))
    return list(session.exec(stmt).all())


def run_nodes_for_run(session: Session, run_id: uuid.UUID) -> list[ManagedPipelineRunNode]:
    return list(
        session.exec(
            select(ManagedPipelineRunNode)
            .where(ManagedPipelineRunNode.run_id == run_id)
            .order_by(col(ManagedPipelineRunNode.node_key))
        ).all()
    )


__all__ = [
    "create_pipeline_run_record",
    "get_pipeline_run",
    "list_pipeline_runs",
    "run_nodes_for_run",
]
