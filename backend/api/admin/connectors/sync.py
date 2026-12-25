import uuid
from datetime import datetime
from typing import Any, Optional, cast

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import select as sa_select
from sqlmodel import col

from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.connectors.sync_history import (
    ConnectorSyncJob,
    recent_connector_sync_jobs,
)
from backend.api.deps import get_session
from backend.core.auth.base import AuthUser

router = APIRouter()


class DownstreamTransformRunSummary(BaseModel):
    """One transform-node execution that ran downstream of a connector sync.

    Surfaces the per-node bookkeeping the managed-pipeline executor
    already records (status, row_count, error_samples, attempt_count)
    so the operator can audit a transform without leaving the pipelines
    page. The (run_id, node_key) pair uniquely identifies the row in
    ``managed_pipeline_run_nodes``.
    """

    run_id: uuid.UUID
    run_node_id: uuid.UUID
    pipeline_definition_id: uuid.UUID
    pipeline_name: str
    transform_id: Optional[uuid.UUID]
    transform_name: str
    node_key: str
    status: str
    attempt_count: int
    row_count: Optional[int]
    error_message: Optional[str]
    skipped_reason: Optional[str]
    started_at: Optional[datetime]
    completed_at: Optional[datetime]


class ConnectorSyncRun(ConnectorSyncJob):
    downstream_transform_runs: list[DownstreamTransformRunSummary] = []


def _downstream_transform_runs_by_job(
    session, job_ids: list[uuid.UUID]
) -> dict[uuid.UUID, list[DownstreamTransformRunSummary]]:
    """Map each IngestionJob id to its downstream transform-node runs.

    The connector-completion dispatcher stamps the originating job id
    into ``ManagedPipelineRun.input_fingerprints['completed_ingestion_job_id']``
    (see ``dispatch_pipeline_triggers_for_connector_completion``). We
    walk that JSONB key, join through the run-node + definition, and
    project per-node bookkeeping (row_count from ``counts``, first
    ``error_samples`` message, attempt_count) into the summary the UI
    renders inline under each sync run.
    """
    if not job_ids:
        return {}
    from sqlalchemy.dialects.postgresql import UUID as PgUUID

    from backend.models.pipelines import (
        ManagedPipelineDefinition,
        ManagedPipelineNode,
        ManagedPipelineNodeType,
        ManagedPipelineRun,
        ManagedPipelineRunNode,
    )
    from backend.models.transforms import Transform
    from backend.modules.managed_pipelines.runs.execution import (
        FINGERPRINT_KEY_COMPLETED_INGESTION_JOB_ID,
    )

    job_id_fingerprint = ManagedPipelineRun.input_fingerprints[
        FINGERPRINT_KEY_COMPLETED_INGESTION_JOB_ID
    ].astext
    # Logically redundant with the .in_(...) filter below — ``->>`` on a
    # missing key returns NULL, and ``NULL IN (...)`` is always NULL —
    # but the planner needs ``? 'completed_ingestion_job_id'`` to prove
    # rows satisfy the partial-index predicate. Without this clause the
    # query seq-scans the full runs table even when the index exists.
    job_id_key_present = ManagedPipelineRun.input_fingerprints.has_key(  # type: ignore[attr-defined]  # noqa: W601
        FINGERPRINT_KEY_COMPLETED_INGESTION_JOB_ID
    )

    columns = [
        cast(Any, ManagedPipelineRun.id),
        cast(Any, ManagedPipelineRun.definition_id),
        job_id_fingerprint.label("job_id_text"),
        cast(Any, ManagedPipelineDefinition.name),
        cast(Any, ManagedPipelineRunNode.id),
        cast(Any, ManagedPipelineRunNode.node_key),
        cast(Any, ManagedPipelineRunNode.status),
        cast(Any, ManagedPipelineRunNode.attempt_count),
        cast(Any, ManagedPipelineRunNode.counts),
        cast(Any, ManagedPipelineRunNode.error_samples),
        cast(Any, ManagedPipelineRunNode.skipped_reason),
        cast(Any, ManagedPipelineRunNode.started_at),
        cast(Any, ManagedPipelineRunNode.completed_at),
        cast(Any, Transform.id),
        cast(Any, Transform.display_name),
    ]
    rows = session.execute(
        sa_select(*columns)
        .join(
            ManagedPipelineRunNode,
            ManagedPipelineRunNode.run_id == ManagedPipelineRun.id,  # type: ignore[arg-type]
        )
        .join(
            ManagedPipelineDefinition,
            ManagedPipelineDefinition.id == ManagedPipelineRun.definition_id,  # type: ignore[arg-type]
        )
        .outerjoin(
            ManagedPipelineNode,
            ManagedPipelineNode.id == ManagedPipelineRunNode.node_id,  # type: ignore[arg-type]
        )
        .outerjoin(
            Transform,
            Transform.id  # type: ignore[arg-type]
            == ManagedPipelineNode.config["transform_id"].astext.cast(PgUUID(as_uuid=True)),
        )
        .where(col(ManagedPipelineRunNode.node_type) == ManagedPipelineNodeType.TRANSFORM_RUN.value)
        .where(job_id_key_present)
        .where(job_id_fingerprint.in_([str(job_id) for job_id in job_ids]))
        .order_by(col(ManagedPipelineRunNode.created_at).asc())
    ).all()

    grouped: dict[uuid.UUID, list[DownstreamTransformRunSummary]] = {}
    for (
        run_id,
        definition_id,
        job_id_text,
        pipeline_name,
        run_node_id,
        node_key,
        node_status,
        attempt_count,
        counts,
        error_samples,
        skipped_reason,
        started_at,
        completed_at,
        transform_id,
        transform_display_name,
    ) in rows:
        try:
            job_uuid = uuid.UUID(job_id_text)
        except (TypeError, ValueError):
            continue
        row_count: Optional[int] = None
        if isinstance(counts, dict):
            raw = counts.get("row_count")
            if isinstance(raw, int):
                row_count = raw
        error_message: Optional[str] = None
        if isinstance(error_samples, list) and error_samples:
            first = error_samples[0]
            if isinstance(first, dict):
                raw_msg = first.get("message")
                if isinstance(raw_msg, str) and raw_msg:
                    error_message = raw_msg
        # Transform may have been archived/deleted since the run; fall
        # back to the node_key so the row is still identifiable.
        display_name = transform_display_name or node_key
        grouped.setdefault(job_uuid, []).append(
            DownstreamTransformRunSummary(
                run_id=run_id,
                run_node_id=run_node_id,
                pipeline_definition_id=definition_id,
                pipeline_name=pipeline_name,
                transform_id=transform_id,
                transform_name=display_name,
                node_key=node_key,
                status=node_status,
                attempt_count=attempt_count,
                row_count=row_count,
                error_message=error_message,
                skipped_reason=skipped_reason,
                started_at=started_at,
                completed_at=completed_at,
            )
        )
    return grouped


@router.get(
    "/connectors/{connector_id}/sync-runs",
    response_model=list[ConnectorSyncRun],
)
def list_connector_sync_runs(
    connector_id: uuid.UUID,
    limit: int = Query(default=10, ge=1, le=25),
    _admin: AuthUser = Depends(
        require_tenant_capability("tenant.integration.manage", read_tenant_records=True)
    ),
) -> list[ConnectorSyncRun]:
    """Return the most-recent IngestionJob runs for a connector.

    Drives the sync-history panel on the connector row. Backed by the
    `ingestion_jobs.connector_id` FK added in migration 0143; pre-0143
    sync rows have `connector_id IS NULL` and won't appear here. The
    25-row cap keeps payloads small — the operator-facing table only
    needs enough history to spot a regression, not a full audit log.

    Each row also carries any ``transform_run`` nodes that fired
    downstream of that sync (connector-completion trigger), so the
    operator can see "did the transform run, on what, with what error"
    without leaving the pipelines page.
    """
    with get_session() as session:
        rows = recent_connector_sync_jobs(session, connector_id, limit)
        downstream_by_job = _downstream_transform_runs_by_job(session, [job.id for job, _ in rows])
        return [
            ConnectorSyncRun.from_job(
                job,
                code,
                downstream_transform_runs=downstream_by_job.get(job.id, []),
            )
            for job, code in rows
        ]


__all__ = ["router"]
