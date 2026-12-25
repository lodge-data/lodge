"""Managed-pipeline progress helpers for connector ingestion jobs."""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Any, Callable

logger = logging.getLogger(__name__)


def advance_pipeline_for_connector_job(
    *,
    connector_id: uuid.UUID,
    job_id: uuid.UUID,
    dispatch_context: dict | None,
    session_factory: Callable[[], Any],
) -> None:
    if not isinstance(dispatch_context, dict):
        return
    if dispatch_context.get("source") != "managed_pipeline":
        return
    raw_run_id = dispatch_context.get("pipeline_run_id")
    if not isinstance(raw_run_id, str) or not raw_run_id:
        return
    try:
        run_id = uuid.UUID(raw_run_id)
    except ValueError:
        logger.warning(
            "Connector job %s carried invalid pipeline_run_id %r",
            job_id,
            raw_run_id,
        )
        return

    try:
        # Match the scheduler process bootstrap before importing the
        # managed-pipeline execution module. Those imports populate the
        # asset/sensor registries and avoid the transforms/assets import
        # cycle that can appear in a bare worker-side lazy import.
        import backend.modules.asset_graph.assets  # noqa: F401
        import backend.modules.asset_graph.sensors.concrete  # noqa: F401
        from backend.models.pipelines import ManagedPipelineRun
        from backend.modules.managed_pipelines.dispatch.queue import queue_pipeline_advance

        with session_factory() as session:
            run = session.get(ManagedPipelineRun, run_id)
            if run is None:
                logger.info(
                    "Connector job %s completed for missing managed pipeline run %s",
                    job_id,
                    run_id,
                )
                return
            queue_pipeline_advance(session, run)
            session.commit()
    except Exception:
        logger.exception(
            "Failed to advance managed pipeline run after connector job completion "
            "connector=%s job=%s run=%s",
            connector_id,
            job_id,
            run_id,
        )


def update_pipeline_connector_progress(
    *,
    job_id: uuid.UUID,
    dispatch_context: dict | None,
    counts: dict,
    phase: str,
    phase_label: str,
    session_factory: Callable[[], Any],
    message: str | None = None,
    recent_errors: list[str] | None = None,
    require_pending_capacity: bool = False,
) -> None:
    """Mirror a running connector job onto its managed-pipeline node."""
    if not isinstance(dispatch_context, dict):
        return
    if dispatch_context.get("source") != "managed_pipeline":
        return
    raw_run_id = dispatch_context.get("pipeline_run_id")
    raw_node_key = dispatch_context.get("pipeline_node_key")
    if not isinstance(raw_run_id, str) or not isinstance(raw_node_key, str):
        return
    try:
        run_id = uuid.UUID(raw_run_id)
    except ValueError:
        return

    try:
        from sqlmodel import select

        from backend.models.pipelines import (
            ManagedPipelineRun,
            ManagedPipelineRunEvent,
            ManagedPipelineRunEventKind,
            ManagedPipelineRunNode,
            ManagedPipelineRunStatus,
        )

        now = datetime.now(timezone.utc)
        with session_factory() as session:
            # Lock the run before its node, the order an advance takes them in. While
            # an advance owns the run, skip: progress is best effort and the advance
            # writes the node's state itself. Waiting here instead deadlocks.
            run = session.exec(
                select(ManagedPipelineRun)
                .where(ManagedPipelineRun.id == run_id)
                .with_for_update(skip_locked=True)
            ).first()
            if run is None:
                return
            run_node = session.exec(
                select(ManagedPipelineRunNode)
                .where(ManagedPipelineRunNode.run_id == run_id)
                .where(ManagedPipelineRunNode.node_key == raw_node_key)
                .limit(1)
            ).first()
            if run_node is None:
                return
            if run_node.status in {
                ManagedPipelineRunStatus.SUCCEEDED.value,
                ManagedPipelineRunStatus.FAILED.value,
                ManagedPipelineRunStatus.CANCELLED.value,
                ManagedPipelineRunStatus.SKIPPED.value,
            }:
                return

            if require_pending_capacity:
                from backend.core.ontology.branch_visibility import is_owned_by, owner_of
                from backend.models.connectors.ingestion_jobs import IngestionJob
                from backend.workers.connector_capacity_progress import WAIT_PHASE

                job = session.exec(
                    select(IngestionJob)
                    .where(IngestionJob.id == job_id)
                    .with_for_update(skip_locked=True)
                ).first()
                if (
                    job is None
                    or run.status not in {"pending", "running"}
                    or job.project_id != run.project_id
                    or job.tenant_id != run.tenant_id
                    or not is_owned_by(job, owner_of(run, session), session)
                    or run_node.project_id != run.project_id
                    or run_node.tenant_id != run.tenant_id
                    or not is_owned_by(run_node, owner_of(run, session), session)
                    or job.status != "pending"
                    or (job.result_details or {}).get("phase") != WAIT_PHASE
                    or not any(
                        isinstance(asset, dict)
                        and asset.get("asset_kind") == "ingestion_job"
                        and asset.get("asset_id") == str(job_id)
                        and asset.get("connector_id") == str(job.connector_id)
                        for asset in run_node.output_assets or []
                    )
                ):
                    return
                previous = run_node.counts or {}
                if previous.get("phase") == WAIT_PHASE and previous.get(
                    "status_message"
                ) == counts.get("status_message"):
                    return

            merged_counts = dict(run_node.counts or {})
            merged_counts.update(counts)
            merged_counts["phase"] = phase
            merged_counts["phase_label"] = phase_label
            run_node.counts = merged_counts
            run_node.updated_at = now
            run.updated_at = now

            payload = {
                "job_id": str(job_id),
                "phase": phase,
                "phase_label": phase_label,
                "counts": merged_counts,
            }
            if message:
                payload["message"] = message[:512]
            if recent_errors:
                payload["recent_errors"] = [str(item)[:512] for item in recent_errors[-5:]]

            session.add(run_node)
            session.add(run)
            session.add(
                ManagedPipelineRunEvent(
                    run_id=run.id,
                    project_id=run.project_id,
                    tenant_id=run.tenant_id,
                    project_branch_id=run.project_branch_id,
                    node_key=raw_node_key,
                    kind=ManagedPipelineRunEventKind.NODE_PROGRESS.value,
                    payload=payload,
                    emitted_at=now,
                )
            )
            session.commit()
    except Exception:
        logger.debug(
            "Failed to mirror connector progress to managed pipeline job=%s run=%s node=%s",
            job_id,
            raw_run_id,
            raw_node_key,
            exc_info=True,
        )


def pipeline_source_progress_reporter(
    *,
    job_id: uuid.UUID,
    dispatch_context: dict | None,
    session_factory: Callable[[], Any],
) -> Callable[[dict[str, Any]], None]:
    def _report(event: dict[str, Any]) -> None:
        if not isinstance(event, dict):
            return
        phase = event.get("phase")
        phase_label = event.get("phase_label")
        if not isinstance(phase, str) or not phase.strip():
            phase = "source_progress"
        if not isinstance(phase_label, str) or not phase_label.strip():
            phase_label = "Connector progress"
        message = event.get("message")
        total = _coerce_progress_int(event.get("total"))
        current = _coerce_progress_int(event.get("current"))
        counts = _source_progress_counts(event)
        if total is not None:
            counts.setdefault("total", total)
            counts.setdefault("total_files", total)
        if current is not None:
            counts.setdefault("current", current)
        if isinstance(message, str) and message.strip():
            counts["status_message"] = message.strip()
        raw_recent_errors = event.get("recent_errors")
        recent_errors = (
            [str(item) for item in raw_recent_errors if item is not None]
            if isinstance(raw_recent_errors, list)
            else None
        )
        update_pipeline_connector_progress(
            job_id=job_id,
            dispatch_context=dispatch_context,
            counts=counts,
            phase=phase.strip(),
            phase_label=phase_label.strip(),
            message=str(message) if message is not None else None,
            recent_errors=recent_errors,
            session_factory=session_factory,
        )

    return _report


def _coerce_progress_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return None


def _source_progress_counts(event: dict[str, Any]) -> dict[str, Any]:
    raw_counts = event.get("counts")
    counts = dict(raw_counts) if isinstance(raw_counts, dict) else {}
    for key in (
        "current",
        "total",
        "item_current",
        "item_total",
        "completed_pages",
        "rows_emitted",
        "successful_rows",
        "error_rows",
        "poll_count",
    ):
        if key in event:
            counts[key] = event[key]
    return counts
