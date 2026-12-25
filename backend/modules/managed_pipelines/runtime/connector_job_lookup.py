"""Lookups for reusing existing connector ingestion jobs during dispatch."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import or_
from sqlmodel import Session, col, select

from backend.core.connectors.jobs.dispatch import (
    dispatch_lock_owner,
    release_dispatch_lock,
)
from backend.models.connectors.ingestion_jobs import IngestionJob
from backend.models.pipelines.enums import (
    ManagedPipelineNodeType,
    ManagedPipelineRunStatus,
    ManagedPipelineTriggerType,
)
from backend.models.pipelines.runs import ManagedPipelineRun, ManagedPipelineRunNode
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines.graph.execution import ExecutionNode
from backend.modules.managed_pipelines.runtime.connector_helpers import _coerce_uuid
from backend.modules.managed_pipelines.service import ManagedPipelineValidationError


def _stream_trigger_connector_id(pipeline_run: ManagedPipelineRun | None) -> uuid.UUID | None:
    if (
        pipeline_run is None
        or pipeline_run.trigger_reason != ManagedPipelineTriggerType.STREAM.value
    ):
        return None
    raw_connector_id = (pipeline_run.input_fingerprints or {}).get("stream_connector_id")
    if raw_connector_id is None:
        return None
    try:
        return uuid.UUID(str(raw_connector_id))
    except ValueError:
        return None


def _latest_completed_connector_job(
    session: Session,
    *,
    project: Project,
    connector_id: uuid.UUID,
    config_overrides: dict[str, Any],
) -> IngestionJob | None:
    stmt = (
        select(IngestionJob)
        .where(IngestionJob.connector_id == connector_id)
        .where(IngestionJob.project_id == project.id)
        .where(IngestionJob.status == "complete")
    )
    if project.tenant_id is None:
        stmt = stmt.where(col(IngestionJob.tenant_id).is_(None))
    else:
        stmt = stmt.where(
            or_(
                col(IngestionJob.tenant_id).is_(None),
                col(IngestionJob.tenant_id) == project.tenant_id,
            )
        )
    jobs = session.exec(
        stmt.order_by(
            col(IngestionJob.completed_at).desc(),
            col(IngestionJob.updated_at).desc(),
        ).limit(10)
    ).all()
    for job in jobs:
        details = job.result_details or {}
        if not isinstance(details, dict):
            continue
        completed_overrides = details.get("connector_config_overrides") or {}
        if completed_overrides == config_overrides:
            return job
    return None


def _active_dispatch_lock_job(
    session: Session,
    *,
    project: Project,
    connector_id: uuid.UUID,
    config_overrides: dict[str, Any],
) -> IngestionJob | None:
    owner = dispatch_lock_owner(connector_id)
    if owner in {None, "1", ""}:
        return None
    try:
        job_id = uuid.UUID(owner)
    except ValueError:
        return None
    job = session.get(IngestionJob, job_id)
    if job is None or job.status not in {"pending", "running"}:
        release_dispatch_lock(connector_id, owner_job_id=owner)
        return None
    if (
        job.connector_id != connector_id
        or job.project_id != project.id
        or (job.tenant_id is not None and job.tenant_id != project.tenant_id)
    ):
        return None
    details = job.result_details or {}
    if not isinstance(details, dict):
        return None
    active_overrides = details.get("connector_config_overrides") or {}
    if active_overrides != config_overrides:
        return None
    return job


def _completed_upstream_connector_job(
    session: Session,
    *,
    project: Project,
    definition_node: ExecutionNode,
    run_nodes: dict[str, ManagedPipelineRunNode],
    connector_id: uuid.UUID,
) -> IngestionJob | None:
    for dependency in definition_node.dependencies or []:
        upstream_key = str(dependency.get("node_key") or "").strip()
        if not upstream_key:
            continue
        upstream = run_nodes.get(upstream_key)
        if upstream is None or upstream.status != ManagedPipelineRunStatus.SUCCEEDED.value:
            continue
        if upstream.node_type != ManagedPipelineNodeType.CONNECTOR_SYNC.value:
            continue
        for asset in upstream.output_assets or []:
            if not isinstance(asset, dict):
                continue
            if asset.get("asset_kind") != "ingestion_job" or not asset.get("asset_id"):
                continue
            asset_connector_id = asset.get("connector_id")
            if asset_connector_id is not None:
                try:
                    if _coerce_uuid(asset_connector_id, "connector_id") != connector_id:
                        continue
                except ManagedPipelineValidationError:
                    continue
            job = session.get(IngestionJob, _coerce_uuid(asset["asset_id"], "job_id"))
            if (
                job is not None
                and job.status == "complete"
                and job.connector_id == connector_id
                and job.project_id == project.id
                and (job.tenant_id is None or job.tenant_id == project.tenant_id)
            ):
                return job
    return None
