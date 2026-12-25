"""Connector-node run lifecycle: cancellation and reconciliation against jobs."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta

from sqlmodel import Session

import backend.modules.managed_pipelines.runs.state as _run_state
import backend.modules.managed_pipelines.runtime.connector_assets as _connector_assets
from backend.core.connectors.jobs.dispatch import release_dispatch_lock
from backend.core.jobs.cancel_flag import clear_cancel_flag, set_cancel_flag
from backend.models.connectors.ingestion_jobs import IngestionJob
from backend.models.pipelines.enums import ManagedPipelineNodeType, ManagedPipelineRunStatus
from backend.models.pipelines.runs import ManagedPipelineRun, ManagedPipelineRunNode
from backend.modules.managed_pipelines.runtime.connector_apply import (
    _run_node_suppresses_connector_outputs,
)
from backend.modules.managed_pipelines.runtime.connector_helpers import _coerce_uuid
from backend.modules.managed_pipelines.service import ManagedPipelineValidationError


def cancel_pending_and_running(
    session: Session,
    run: ManagedPipelineRun,
    run_nodes: dict[str, ManagedPipelineRunNode],
    now: datetime,
) -> None:
    """Mark every still-incomplete node cancelled and notify running connector jobs."""
    from backend.modules.managed_pipelines.ontology.readiness import cancel_owned_requests

    cancel_owned_requests(session, run=run, assets=run.output_assets or [])
    for run_node in run_nodes.values():
        cancel_owned_requests(session, run=run, assets=run_node.output_assets or [])
        if run_node.status not in {
            ManagedPipelineRunStatus.PENDING.value,
            ManagedPipelineRunStatus.RUNNING.value,
            # A gate node parked on a mid-chain approval is not terminal:
            # cancelling the run must terminate it too, not leave it awaiting.
            ManagedPipelineRunStatus.AWAITING_APPROVAL.value,
        }:
            continue
        if (
            run_node.status == ManagedPipelineRunStatus.RUNNING.value
            and run_node.node_type == ManagedPipelineNodeType.CONNECTOR_SYNC.value
        ):
            _cancel_connector_job(session, run_node, now)
        elif (
            run_node.status == ManagedPipelineRunStatus.RUNNING.value
            and run_node.node_type == ManagedPipelineNodeType.MODEL_PREDICT.value
        ):
            from backend.modules.managed_pipelines.model_runtime import cancel_model_predict_node

            cancel_model_predict_node(session, run_node)
        elif (
            run_node.status == ManagedPipelineRunStatus.RUNNING.value
            and run_node.node_type == ManagedPipelineNodeType.MODEL_TRAIN.value
        ):
            from backend.modules.managed_pipelines.model_training_runtime import (
                cancel_model_train_node,
            )

            cancel_model_train_node(session, run_node)
        run_node.status = ManagedPipelineRunStatus.CANCELLED.value
        run_node.completed_at = now
        if run_node.started_at is None:
            run_node.started_at = now
        run_node.skipped_reason = "operator cancelled the pipeline run"
        session.add(run_node)


#: A connector sync still unstarted this long after it was queued means the
#: queued message itself was lost (broker flush, dropped delivery); a healthy
#: queue claims within minutes. Mirrors the agent-node dispatch staleness so the
#: two silent-death shapes are handled the same way.
_CONNECTOR_DISPATCH_STALE_AFTER = timedelta(hours=24)


def _connector_sync_stale_after() -> timedelta:
    """The connector actor's time limit plus slack.

    Past this a *started* sync's worker died without finalising (SIGKILL, OOM);
    ``notify_shutdown`` already covers graceful deploy restarts, so this is the
    ungraceful-death backstop. Derived from the actor's declared limit so
    raising one moves the other.
    """
    from backend.workers.ingest import CONNECTOR_SYNC_TIME_LIMIT_MS

    return timedelta(milliseconds=CONNECTOR_SYNC_TIME_LIMIT_MS) + timedelta(hours=1)


def _connector_job_stale_kind(job: IngestionJob, now: datetime) -> str | None:
    """Classify a still-active connector ingestion job's staleness.

    ``"unclaimed"``: queued but never started -- the sync message was lost, so
    the pipeline node would otherwise wait on it forever (the exact shape that
    stranded the World Monitor runs). ``"claimed"``: started but silent past the
    actor's time limit -- the worker died without finalising. ``None``: healthy,
    or legitimately parked on a scheduled transient retry.
    """
    if job.status == "pending":
        from backend.core.connectors.jobs.retries import CAPACITY_WAIT_PHASE

        details = job.result_details or {}
        # A capacity-deferred message is still alive while its worker keeps
        # reporting that wait. Do not mistake a long queue for a lost message.
        anchor = (
            job.updated_at
            if isinstance(details, dict) and details.get("phase") == CAPACITY_WAIT_PHASE
            else job.created_at
        )
        if anchor is not None and now - anchor > _CONNECTOR_DISPATCH_STALE_AFTER:
            return "unclaimed"
        return None
    if job.status == "running":
        if _job_is_waiting_for_transient_retry(job):
            # A scheduled retry message is in flight; this is waiting, not death.
            return None
        anchor = job.started_at or job.updated_at or job.created_at
        if anchor is not None and now - anchor > _connector_sync_stale_after():
            return "claimed"
        return None
    return None


def _retry_or_fail_connector_node(
    run_node: ManagedPipelineRunNode,
    now: datetime,
    *,
    message: str,
    max_attempts: int,
) -> None:
    """Reset a connector node for another attempt, or fail it once exhausted.

    Shared by the terminal-failure and stale-worker paths: a worker that ran and
    did not succeed consumes one of the node's attempts.
    """
    if run_node.attempt_count < max_attempts:
        _run_state.reset_node_for_retry(run_node, message=message)
    else:
        _run_state.mark_node_failed(run_node, now=now, message=message)


def reconcile_connector_node(
    session: Session,
    run_node: ManagedPipelineRunNode,
    now: datetime,
    *,
    max_attempts: int,
) -> bool:
    job_id = _ingestion_job_id_from_node(run_node)
    if job_id is None:
        _run_state.mark_node_failed(
            run_node,
            now=now,
            message="connector node has no ingestion job id",
        )
        session.add(run_node)
        return True

    job = session.get(IngestionJob, job_id)
    if job is None:
        _run_state.mark_node_failed(
            run_node,
            now=now,
            message="connector ingestion job disappeared",
        )
        session.add(run_node)
        return True
    if not _job_matches_run_node_scope(job, run_node):
        _run_state.mark_node_failed(
            run_node,
            now=now,
            message="connector ingestion job is outside pipeline node scope",
        )
        session.add(run_node)
        return True
    if job.status in {"pending", "running"}:
        stale_kind = _connector_job_stale_kind(job, now)
        if stale_kind is not None:
            # The queued/running sync will never finalise (lost message, or a
            # dead worker). Release it and let the node retry or fail instead of
            # waiting on it forever -- the failure mode that froze runs as
            # permanently "running" with no error.
            message = (
                "connector sync was queued but never started; its worker message "
                "was lost, so the run would otherwise wait on it indefinitely"
                if stale_kind == "unclaimed"
                else "connector sync started but never reported a result; its "
                "worker died without finalising"
            )
            job.status = "cancelled"
            job.completed_at = now
            job.updated_at = now
            job.error_message = job.error_message or message
            session.add(job)
            if job.connector_id is not None:
                release_dispatch_lock(job.connector_id, owner_job_id=job.id)
                clear_cancel_flag(job.id)
            if stale_kind == "unclaimed":
                # The queued sync never started, so it never consumed an attempt.
                # Re-dispatch and hand the attempt back so a lost broker message
                # does not burn the node's retry budget (mirrors agent nodes).
                _run_state.reset_node_for_retry(run_node, message=message)
                _run_state.refund_attempt(run_node)
            else:
                # "claimed": a worker ran and died; treat it like any failed
                # attempt so a genuinely broken sync still terminates.
                _retry_or_fail_connector_node(
                    run_node, now, message=message, max_attempts=max_attempts
                )
            session.add(run_node)
            return True
        live_counts = _connector_assets.job_counts(job)
        # Carries the transient-retry explanation (attempt N of M, the delay,
        # and the underlying error) onto the node. This assignment replaces
        # ``counts`` wholesale, so anything omitted here is dropped on every
        # reconcile pass -- which is how the retry error stayed invisible.
        live_counts.update(_connector_assets.job_diagnostics(job))
        _connector_assets.carry_live_counts(run_node.counts, live_counts)
        if run_node.counts != live_counts:
            run_node.counts = live_counts
            session.add(run_node)
        return False
    if job.status == "complete":
        _run_state.mark_node_succeeded(
            run_node,
            now=now,
            counts=_connector_assets.job_counts(job),
            output_assets=_connector_assets.job_output_assets(
                job,
                session=session,
                internal_outputs=_run_node_suppresses_connector_outputs(run_node),
            ),
        )
    elif job.status == "cancelled":
        _run_state.mark_node_failed(
            run_node,
            now=now,
            message="connector ingestion job was cancelled",
            status=ManagedPipelineRunStatus.CANCELLED.value,
        )
    else:
        message = job.error_message or "connector ingestion job failed"
        details = job.result_details or {}
        if isinstance(details, dict) and details.get("error_terminal") is True:
            kind = details.get("error_kind")
            needs_connection = kind in {"auth_revoked", "permission_drift", "credentials_corrupted"}
            _run_state.mark_node_failed(
                run_node,
                now=now,
                message=message,
                status=(
                    ManagedPipelineRunStatus.BLOCKED.value
                    if needs_connection
                    else ManagedPipelineRunStatus.FAILED.value
                ),
                kind=kind if isinstance(kind, str) else None,
            )
        else:
            _retry_or_fail_connector_node(run_node, now, message=message, max_attempts=max_attempts)
    session.add(run_node)
    return True


def _cancel_connector_job(
    session: Session,
    run_node: ManagedPipelineRunNode,
    now: datetime,
) -> None:
    for asset in run_node.output_assets or []:
        if not isinstance(asset, dict):
            continue
        if asset.get("asset_kind") != "ingestion_job" or not asset.get("asset_id"):
            continue
        try:
            job_id = _coerce_uuid(asset["asset_id"], "job_id")
        except ManagedPipelineValidationError:
            continue
        job = session.get(IngestionJob, job_id)
        if job is None:
            continue
        if not _job_matches_run_node_scope(job, run_node):
            continue
        if job.status == "pending":
            job.status = "cancelled"
            job.completed_at = now
            job.updated_at = now
            job.error_message = job.error_message or "cancelled before connector worker started"
            session.add(job)
            if job.connector_id is not None:
                release_dispatch_lock(job.connector_id, owner_job_id=job.id)
        elif job.status == "running":
            if _job_is_waiting_for_transient_retry(job):
                job.status = "cancelled"
                job.completed_at = now
                job.updated_at = now
                job.error_message = job.error_message or "cancelled before connector retry started"
                session.add(job)
                if job.connector_id is not None:
                    release_dispatch_lock(job.connector_id, owner_job_id=job.id)
                clear_cancel_flag(job_id)
            else:
                set_cancel_flag(job_id)
        elif job.status in {"complete", "failed", "cancelled"}:
            if job.connector_id is not None:
                release_dispatch_lock(job.connector_id, owner_job_id=job.id)


def _job_is_waiting_for_transient_retry(job: IngestionJob) -> bool:
    details = job.result_details or {}
    return isinstance(details, dict) and details.get("phase") == "retrying_transient_failure"


def _ingestion_job_id_from_node(run_node: ManagedPipelineRunNode) -> uuid.UUID | None:
    for asset in run_node.output_assets or []:
        if not isinstance(asset, dict):
            continue
        if asset.get("asset_kind") == "ingestion_job" and asset.get("asset_id"):
            return _coerce_uuid(asset["asset_id"], "job_id")
    return None


def _job_matches_run_node_scope(job: IngestionJob, run_node: ManagedPipelineRunNode) -> bool:
    if job.project_id != run_node.project_id:
        return False
    if job.tenant_id is not None and job.tenant_id != run_node.tenant_id:
        return False
    return _job_matches_node_connector(job, run_node)


def _job_matches_node_connector(job: IngestionJob, run_node: ManagedPipelineRunNode) -> bool:
    connector_ids: list[uuid.UUID] = []
    for asset in run_node.output_assets or []:
        if not isinstance(asset, dict):
            continue
        raw_connector_id = asset.get("connector_id")
        if raw_connector_id is None:
            continue
        try:
            connector_ids.append(_coerce_uuid(raw_connector_id, "connector_id"))
        except ManagedPipelineValidationError:
            return False
    if not connector_ids:
        return True
    return job.connector_id in connector_ids
