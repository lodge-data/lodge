"""Downstream sweep freshness for managed pipeline runs."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import func
from sqlmodel import Session, col, select

from backend.config import settings
from backend.models.assets.graph_executions import (
    AssetGraphExecution,
    AssetGraphExecutionStatus,
)
from backend.models.events.domain_events import DomainEvent
from backend.models.operations.scheduled_task_states import ScheduledTaskState
from backend.models.pipelines import ManagedPipelineRun, ManagedPipelineRunStatus
from backend.modules.managed_pipelines.freshness.types import (
    DownstreamSweepStatus,
    FreshnessStatus,
)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _normalise_tz(value: Optional[datetime]) -> Optional[datetime]:
    if value is None or value.tzinfo is not None:
        return value
    return value.replace(tzinfo=timezone.utc)


# Task name registered in scheduled_task_state for the OpenSearch sweep.
# Must match the PeriodicTask name in
# ``backend/core/ops/scheduled_tasks.py``.
_OPENSEARCH_SWEEP_TASK_NAME = "search_index_2m"


def _document_chunks_event_count_for_run(session: Session, run: ManagedPipelineRun) -> int:
    """Count document.chunks.materialized events attributable to this run.

    Connector_sync nodes attach their ``IngestionJob.id`` as an
    ``ingestion_job`` output asset (``execution.py::_job_output_assets``).
    The ingest worker publishes
    ``document.chunks.materialized`` DomainEvents that carry
    ``payload["ingestion_job_id"]`` (see
    ``backend/workers/ingest.py::_announce_documents_ingested``). Joining
    those two lets us tell whether *any* documents were materialized
    by this run, which decides whether chunk+embed and vector index
    are "applicable" to the run at all.
    """
    job_ids: list[str] = []
    for asset in run.output_assets or []:
        if asset.get("asset_kind") == "ingestion_job" and asset.get("asset_id"):
            job_ids.append(str(asset["asset_id"]))
    if not job_ids:
        return 0
    statement = (
        select(func.count(col(DomainEvent.id)))
        .where(col(DomainEvent.verb) == "document.chunks.materialized")
        .where(DomainEvent.payload["ingestion_job_id"].as_string().in_(job_ids))
    )
    result = session.exec(statement).one()
    if isinstance(result, tuple):
        result = result[0]
    return int(result or 0)


def _next_cron_tick_after(cron_expr: str, anchor: datetime) -> Optional[datetime]:
    """Return the next datetime a cron expression fires after ``anchor``.

    Best-effort wrapper around the canonical ``compute_next_run``
    helper that handles UTC normalisation already. Returns None on a
    malformed expression so the freshness response degrades to
    "no estimate" rather than failing the whole sweep panel.
    """
    from backend.core.ops.scheduled_tasks import compute_next_run

    try:
        return compute_next_run(cron_expr, anchor)
    except Exception:
        return None


def downstream_sweep_status(
    session: Session,
    run: ManagedPipelineRun,
    *,
    now: Optional[datetime] = None,
) -> list[DownstreamSweepStatus]:
    """Compute up-to-date status for the three downstream sweeps.

    chunk+embed and vector_index live inside
    ``IngestionPipeline.process_file`` and run synchronously with
    connector_sync for any stream whose ``emit_documents`` is true.
    They cannot be "behind" because the pipeline does not commit
    documents until embedding and the pgvector upsert succeed. Their
    status is therefore:

    - ``FRESH`` (applicable=True): the run produced at least one
      ``document.chunks.materialized`` event.
    - n/a (applicable=False): the run produced no document events,
      typically because every stream had ``emit_documents=false`` (the
      CoinGecko-style ``materialize_tables=true`` shape).

    OpenSearch runs as a separate scheduled task. ``last_run_at`` is
    read from ``ScheduledTaskState``; a run is "caught up" when the
    sweep has ticked at or after the run's ``completed_at``. Otherwise
    we count ``domain_events`` emitted in the project since the
    sweep's last tick and report ``events_behind``.
    """
    now = now or _utcnow()

    # ---- chunk+embed and vector_index: inline with connector_sync ----
    document_events = _document_chunks_event_count_for_run(session, run)
    if document_events > 0:
        chunk_status = FreshnessStatus.FRESH
        chunk_reason = (
            f"{document_events} document.chunks.materialized events from this run; "
            "chunk + embed and vector upserts ran inline in IngestionPipeline.process_file"
        )
        chunk_applicable = True
    else:
        chunk_status = FreshnessStatus.UNKNOWN
        chunk_reason = (
            "no documents were emitted by this run (materialize_tables=true on the "
            "connector means streams set emit_documents=false, so chunk+embed and "
            "vector index do not run)"
        )
        chunk_applicable = False

    chunk = DownstreamSweepStatus(
        sweep_id="chunk_embed",
        label="Chunk + embed",
        applicable=chunk_applicable,
        status=chunk_status,
        reason=chunk_reason,
    )
    vector = DownstreamSweepStatus(
        sweep_id="vector_index",
        label="Vector index sync",
        applicable=chunk_applicable,
        status=chunk_status,
        reason=chunk_reason,
    )

    # ---- OpenSearch sweep ----
    opensearch_enabled = bool(getattr(settings, "opensearch_enabled", False))
    sweep_enabled = bool(getattr(settings, "scheduled_search_index_enabled", True))
    if not opensearch_enabled:
        opensearch = DownstreamSweepStatus(
            sweep_id="opensearch",
            label="OpenSearch sweep",
            applicable=False,
            status=FreshnessStatus.UNKNOWN,
            reason="opensearch_enabled=false",
        )
    elif not sweep_enabled:
        opensearch = DownstreamSweepStatus(
            sweep_id="opensearch",
            label="OpenSearch sweep",
            applicable=False,
            status=FreshnessStatus.UNKNOWN,
            reason="scheduled_search_index_enabled=false",
        )
    else:
        last_state = session.exec(
            select(ScheduledTaskState).where(
                ScheduledTaskState.task_name == _OPENSEARCH_SWEEP_TASK_NAME
            )
        ).first()
        last_run_at = _normalise_tz(last_state.last_run_at) if last_state else None
        completed_at = _normalise_tz(run.completed_at)
        cron_expr = getattr(settings, "scheduled_search_index_cron", "*/2 * * * *")
        next_run_at = _next_cron_tick_after(cron_expr, last_run_at or now)
        events_behind: Optional[int] = None
        if completed_at is None:
            status = FreshnessStatus.UNKNOWN
            reason = "pipeline run has not completed yet"
        elif last_run_at is None:
            status = FreshnessStatus.STALE
            reason = "OpenSearch sweep has not run yet"
        elif last_run_at >= completed_at:
            status = FreshnessStatus.FRESH
            reason = "sweep ticked after this run completed"
            events_behind = 0
        else:
            # Sweep last ran before this run completed; count events
            # in the project that the sweep has not yet seen.
            statement = (
                select(func.count(col(DomainEvent.id)))
                .where(col(DomainEvent.project_id) == run.project_id)
                .where(col(DomainEvent.emitted_at) > last_run_at)
            )
            count_value = session.exec(statement).one()
            if isinstance(count_value, tuple):
                count_value = count_value[0]
            events_behind = int(count_value or 0)
            status = FreshnessStatus.FRESH if events_behind == 0 else FreshnessStatus.STALE
            reason = (
                f"{events_behind} events emitted since the last sweep at {last_run_at.isoformat()}"
            )
        opensearch = DownstreamSweepStatus(
            sweep_id="opensearch",
            label="OpenSearch sweep",
            applicable=True,
            status=status,
            reason=reason,
            last_run_at=last_run_at,
            next_run_at=next_run_at,
            events_behind=events_behind,
        )

    ontology = _ontology_projection_status(session, run)

    return [chunk, vector, opensearch, ontology]


def _ontology_projection_status(
    session: Session,
    run: ManagedPipelineRun,
) -> DownstreamSweepStatus:
    from backend.modules.managed_pipelines.ontology.readiness import READINESS_ROLE

    readiness = [asset for asset in run.output_assets or [] if asset.get("role") == READINESS_ROLE]
    if readiness:
        readiness_failure = next(
            (asset for asset in readiness if asset.get("status") in {"failed", "cancelled"}), None
        )
        pending = sum(asset.get("status") != "completed" for asset in readiness)
        if readiness_failure or pending:
            return DownstreamSweepStatus(
                sweep_id="ontology_projection",
                label="Ontology projection",
                applicable=True,
                status=FreshnessStatus.FAILED if readiness_failure else FreshnessStatus.STALE,
                reason=str(readiness_failure.get("reason") or "Ontology materialization failed")
                if readiness_failure
                else f"Waiting for {pending} ontology materialization(s) to finish.",
            )
        if not any(
            asset.get("role") == "pipeline_border_ontology_dispatch"
            for asset in run.output_assets or []
        ):
            return DownstreamSweepStatus(
                sweep_id="ontology_projection",
                label="Ontology projection",
                applicable=True,
                status=FreshnessStatus.FRESH,
                reason="Required ontology materializations completed.",
                events_behind=0,
                last_run_at=run.completed_at,
            )
    if run.completed_at is None:
        return DownstreamSweepStatus(
            sweep_id="ontology_projection",
            label="Ontology projection",
            applicable=True,
            status=FreshnessStatus.UNKNOWN,
            reason="pipeline run has not completed yet",
        )

    output_assets = [asset for asset in (run.output_assets or []) if isinstance(asset, dict)]
    blockers = [
        asset for asset in output_assets if asset.get("role") == "pipeline_border_ontology_contract"
    ]
    if blockers:
        return DownstreamSweepStatus(
            sweep_id="ontology_projection",
            label="Ontology projection",
            applicable=True,
            status=FreshnessStatus.STALE,
            reason=f"{len(blockers)} terminal asset ontology contract(s) are blocked.",
        )

    dispatches = [
        asset for asset in output_assets if asset.get("role") == "pipeline_border_ontology_dispatch"
    ]
    if not dispatches:
        if run.status != ManagedPipelineRunStatus.SUCCEEDED.value:
            reason = (
                f"Pipeline ended as {run.status} before terminal ontology projection could run."
            )
            if run.terminal_error_summary:
                reason = f"{reason} {run.terminal_error_summary}"
            return DownstreamSweepStatus(
                sweep_id="ontology_projection",
                label="Ontology projection",
                applicable=True,
                status=(
                    FreshnessStatus.FAILED
                    if run.status == ManagedPipelineRunStatus.FAILED.value
                    else FreshnessStatus.UNKNOWN
                ),
                reason=reason,
            )
        return DownstreamSweepStatus(
            sweep_id="ontology_projection",
            label="Ontology projection",
            applicable=True,
            status=FreshnessStatus.UNKNOWN,
            reason=("No ontology dispatch was recorded at the pipeline materialization border."),
        )

    execution_ids = [
        execution_id
        for asset in dispatches
        if (
            execution_id := _coerce_uuid_or_none(
                asset.get("asset_graph_execution_id") or asset.get("asset_id")
            )
        )
        is not None
    ]
    executions: list[AssetGraphExecution] = []
    if execution_ids:
        executions = list(
            session.scalars(
                select(AssetGraphExecution).where(col(AssetGraphExecution.id).in_(execution_ids))
            ).all()
        )
    if len(executions) != len(dispatches):
        return DownstreamSweepStatus(
            sweep_id="ontology_projection",
            label="Ontology projection",
            applicable=True,
            status=FreshnessStatus.UNKNOWN,
            reason="Ontology dispatch was recorded but its execution row is missing.",
        )

    statuses = {execution.status for execution in executions}
    if AssetGraphExecutionStatus.DEAD_LETTER in statuses:
        failed = next(
            execution
            for execution in executions
            if execution.status == AssetGraphExecutionStatus.DEAD_LETTER
        )
        return DownstreamSweepStatus(
            sweep_id="ontology_projection",
            label="Ontology projection",
            applicable=True,
            status=FreshnessStatus.FAILED,
            reason=failed.last_error or "Ontology projection exhausted retries.",
            last_run_at=failed.last_finished_at,
        )
    if statuses <= {AssetGraphExecutionStatus.SUCCEEDED}:
        latest_finished_at = max(
            (execution.last_finished_at for execution in executions if execution.last_finished_at),
            default=None,
        )
        return DownstreamSweepStatus(
            sweep_id="ontology_projection",
            label="Ontology projection",
            applicable=True,
            status=FreshnessStatus.FRESH,
            reason=f"{len(executions)} ontology dispatch(es) completed.",
            last_run_at=latest_finished_at,
            events_behind=0,
        )
    running_count = sum(
        1
        for execution in executions
        if execution.status in {AssetGraphExecutionStatus.QUEUED, AssetGraphExecutionStatus.RUNNING}
    )
    return DownstreamSweepStatus(
        sweep_id="ontology_projection",
        label="Ontology projection",
        applicable=True,
        status=FreshnessStatus.UNKNOWN,
        reason=f"{running_count} ontology dispatch(es) queued or running.",
    )


def _coerce_uuid_or_none(value: object) -> uuid.UUID | None:
    if value in (None, ""):
        return None
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError):
        return None


__all__ = ["_ontology_projection_status", "downstream_sweep_status"]
