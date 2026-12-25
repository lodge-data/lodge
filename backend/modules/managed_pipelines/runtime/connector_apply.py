"""Apply an ingestion-job status onto a managed-pipeline connector run node."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlmodel import Session

import backend.modules.managed_pipelines.runs.state as _run_state
import backend.modules.managed_pipelines.runtime.connector_assets as _connector_assets
from backend.models.connectors.ingestion_jobs import IngestionJob
from backend.models.pipelines.enums import ManagedPipelineNodeType, ManagedPipelineRunStatus
from backend.models.pipelines.runs import ManagedPipelineRun, ManagedPipelineRunNode
from backend.modules.managed_pipelines.graph.execution import ExecutionNode
from backend.modules.managed_pipelines.runtime.connector_helpers import (
    CONNECTOR_SUPPRESS_OUTPUTS_KEY,
    _coerce_uuid,
)


def mark_completed_connector_nodes(
    session: Session,
    *,
    run: ManagedPipelineRun,
    definition_nodes: dict[str, ExecutionNode],
    run_nodes: dict[str, ManagedPipelineRunNode],
    connector_id: uuid.UUID,
    job_id: uuid.UUID,
    now: datetime,
) -> None:
    """Treat a connector-completion trigger as the connector node output."""
    job = session.get(IngestionJob, job_id)
    job_matches_scope = (
        job is not None
        and job.connector_id == connector_id
        and job.project_id == run.project_id
        and job.tenant_id == run.tenant_id
    )
    for definition_node in definition_nodes.values():
        if definition_node.node_type != ManagedPipelineNodeType.CONNECTOR_SYNC.value:
            continue
        raw_connector_id = definition_node.config.get("connector_id")
        if (
            raw_connector_id is None
            or _coerce_uuid(raw_connector_id, "connector_id") != connector_id
        ):
            continue
        run_node = run_nodes.get(definition_node.node_key)
        if run_node is None or run_node.status != ManagedPipelineRunStatus.PENDING.value:
            continue
        run_node.attempt_count = max(run_node.attempt_count, 1)
        run_node.started_at = now
        if not job_matches_scope or job is None:
            _run_state.mark_node_failed(
                run_node,
                now=now,
                message="connector completion trigger referenced a job outside scope",
            )
        else:
            apply_job_to_run_node(
                run_node,
                job,
                now=now,
                session=session,
                suppress_connector_outputs=bool(
                    definition_node.config.get(CONNECTOR_SUPPRESS_OUTPUTS_KEY)
                ),
            )
        session.add(run_node)


def apply_job_to_run_node(
    run_node: ManagedPipelineRunNode,
    job: IngestionJob,
    *,
    now: datetime,
    session: Session | None = None,
    suppress_connector_outputs: bool | None = None,
) -> None:
    if job.status in {"pending", "running"}:
        _run_state.mark_node_running(run_node, now)
    elif job.status == "complete":
        _run_state.mark_node_succeeded(
            run_node,
            now=now,
            counts=_connector_assets.job_counts(job),
            output_assets=_connector_assets.job_output_assets(
                job,
                session=session,
                internal_outputs=(
                    _run_node_suppresses_connector_outputs(run_node)
                    if suppress_connector_outputs is None
                    else suppress_connector_outputs
                ),
            ),
        )
    elif job.status == "cancelled":
        _run_state.mark_node_failed(
            run_node,
            now=now,
            message="observed connector sync was cancelled",
            status=ManagedPipelineRunStatus.CANCELLED.value,
        )
    else:
        _run_state.mark_node_failed(
            run_node,
            now=now,
            message=job.error_message or "observed connector sync failed",
        )


def _run_node_suppresses_connector_outputs(run_node: ManagedPipelineRunNode) -> bool:
    return _contains_connector_suppression(run_node.input_fingerprints or {})


def _contains_connector_suppression(value: Any) -> bool:
    if isinstance(value, dict):
        if value.get(CONNECTOR_SUPPRESS_OUTPUTS_KEY) is True:
            return True
        return any(_contains_connector_suppression(item) for item in value.values())
    if isinstance(value, list):
        return any(_contains_connector_suppression(item) for item in value)
    return False
