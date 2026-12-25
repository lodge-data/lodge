"""Scheduled ontology history purge task.

Age-based hard deletes for the unbounded ontology history tables. Each
table has its own retention window (``0`` disables that table's purge)
and its own safety guard so the purge can never delete rows that other
surfaces still depend on:

- ``ontology_projection_runs``: terminal runs whose ``completed_at`` is
  past the window, plus stuck ``running`` rows whose ``started_at`` is
  past the window. GUARD: the newest run per
  (tenant, source_asset_kind, source_asset_id, projector_id) is never
  deleted — completeness reads latest-run-per-asset.
- ``domain_events``: rows whose ``emitted_at`` is past the window. The
  audit log lives in the separate ``audit_log`` table and is untouched.
- ``ontology_raw_observations``: only ``resolution_status='resolved'``
  rows whose ``updated_at`` (approximates resolution time) is past the
  window. GUARD: unresolved rows are never deleted regardless of age —
  they are the triage queue and the parked parse-failure payloads.
- ``asset_graph_executions``: orphans only — rows on the ``documents``
  partition dimension whose partition document row no longer exists.
  Non-dead-letter orphans are queue garbage and go on any purge tick;
  ``dead_letter`` orphans are failure evidence and only go once past the
  window. GUARD: rows whose document still exists (including succeeded
  rows, the extraction freshness ledger) are exempt unconditionally.
- ``ontology_extraction_batches``: terminal batches whose terminal
  timestamp is past the window; child batch-document rows go with them
  via the FK cascade.

Writes a ``retention.ontology_history_purge.scheduled`` audit event on
success and failure, mirroring the document retention purge task.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Sequence, cast

import sqlalchemy as sa
from sqlalchemy.engine import CursorResult
from sqlalchemy.orm import aliased
from sqlmodel import Session, col

from backend.config import settings
from backend.core.ops.audit_log import record_event
from backend.models.assets.graph_executions import (
    AssetGraphExecution,
    AssetGraphExecutionStatus,
)
from backend.models.documents.documents import Document
from backend.models.events.domain_events import DomainEvent
from backend.models.knowledge.ontology_extraction_batches import (
    BATCH_TERMINAL_STATUSES,
    OntologyExtractionBatch,
)
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.knowledge.ontology_resolution_observations import (
    RESOLUTION_RESOLVED,
    OntologyRawObservation,
)
from backend.modules.ontology.projection.contract import (
    PROJECTION_RUN_STATUS_BLOCKED,
    PROJECTION_RUN_STATUS_COMPLETED,
    PROJECTION_RUN_STATUS_FAILED,
    PROJECTION_RUN_STATUS_RUNNING,
)

logger = logging.getLogger(__name__)

# Terminal projection-run statuses. Matches the terminal set the proof
# module uses ("completed_with_errors" has no contract constant).
PROJECTION_RUN_TERMINAL_STATUSES: frozenset[str] = frozenset(
    {
        PROJECTION_RUN_STATUS_COMPLETED,
        "completed_with_errors",
        PROJECTION_RUN_STATUS_FAILED,
        PROJECTION_RUN_STATUS_BLOCKED,
    }
)

PROJECTION_RUN_PURGEABLE_STATUSES: frozenset[str] = PROJECTION_RUN_TERMINAL_STATUSES | {
    PROJECTION_RUN_STATUS_RUNNING
}

# Sentinel distinguishing "do not filter by tenant" from "tenant IS NULL"
# (tenant_id=None is a real scope in this codebase).
_UNSCOPED_TENANT: Any = object()

# Runs deleted per statement. Each deleted run costs one FK probe into every
# referencing table, so a slice of 500 stays well inside a statement timeout.
PROJECTION_RUN_PURGE_BATCH = 500


@dataclass(frozen=True)
class OntologyHistoryPurgeResult:
    projection_runs_purged: int
    projection_run_cutoff: datetime | None
    domain_events_purged: int
    domain_event_cutoff: datetime | None
    raw_observations_purged: int
    raw_observation_cutoff: datetime | None
    asset_graph_executions_purged: int
    asset_graph_execution_cutoff: datetime | None
    extraction_batches_purged: int
    extraction_batch_cutoff: datetime | None


def run_scheduled_ontology_history_purge(session: Session) -> None:
    """Purge aged ontology history rows and record the outcome."""
    try:
        result = purge_expired_ontology_history(session)
    except Exception as exc:
        record_event(
            session=session,
            event_type="retention.ontology_history_purge.scheduled",
            outcome="failure",
            actor=None,
            actor_email="scheduler",
            details={"error": str(exc)[:500]},
        )
        raise

    logger.info(
        "Scheduled ontology history purge: %d projection runs, %d domain events, "
        "%d resolved raw observations, %d orphaned asset-graph executions, "
        "%d terminal extraction batches removed",
        result.projection_runs_purged,
        result.domain_events_purged,
        result.raw_observations_purged,
        result.asset_graph_executions_purged,
        result.extraction_batches_purged,
    )
    record_event(
        session=session,
        event_type="retention.ontology_history_purge.scheduled",
        actor=None,
        actor_email="scheduler",
        details={
            "projection_runs_purged": result.projection_runs_purged,
            "projection_run_cutoff": _iso_or_none(result.projection_run_cutoff),
            "domain_events_purged": result.domain_events_purged,
            "domain_event_cutoff": _iso_or_none(result.domain_event_cutoff),
            "raw_observations_purged": result.raw_observations_purged,
            "raw_observation_cutoff": _iso_or_none(result.raw_observation_cutoff),
            "asset_graph_executions_purged": result.asset_graph_executions_purged,
            "asset_graph_execution_cutoff": _iso_or_none(result.asset_graph_execution_cutoff),
            "extraction_batches_purged": result.extraction_batches_purged,
            "extraction_batch_cutoff": _iso_or_none(result.extraction_batch_cutoff),
        },
    )


def purge_expired_ontology_history(
    session: Session,
    *,
    now: datetime | None = None,
) -> OntologyHistoryPurgeResult:
    """Run every per-table purge; a window of 0 disables that table."""
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)

    run_cutoff = _window_cutoff(current, settings.ontology_projection_run_retention_days)
    event_cutoff = _window_cutoff(current, settings.domain_event_retention_days)
    observation_cutoff = _window_cutoff(current, settings.ontology_raw_observation_retention_days)
    execution_cutoff = _window_cutoff(current, settings.asset_graph_execution_retention_days)
    batch_cutoff = _window_cutoff(current, settings.ontology_extraction_batch_retention_days)

    return OntologyHistoryPurgeResult(
        projection_runs_purged=(
            purge_projection_run_history(session, cutoff=run_cutoff, commit_batches=True)
            if run_cutoff is not None
            else 0
        ),
        projection_run_cutoff=run_cutoff,
        domain_events_purged=(
            purge_expired_domain_events(session, cutoff=event_cutoff)
            if event_cutoff is not None
            else 0
        ),
        domain_event_cutoff=event_cutoff,
        raw_observations_purged=(
            purge_resolved_raw_observations(session, cutoff=observation_cutoff)
            if observation_cutoff is not None
            else 0
        ),
        raw_observation_cutoff=observation_cutoff,
        asset_graph_executions_purged=(
            purge_orphaned_asset_graph_executions(session, cutoff=execution_cutoff)
            if execution_cutoff is not None
            else 0
        ),
        asset_graph_execution_cutoff=execution_cutoff,
        extraction_batches_purged=(
            purge_terminal_extraction_batches(session, cutoff=batch_cutoff)
            if batch_cutoff is not None
            else 0
        ),
        extraction_batch_cutoff=batch_cutoff,
    )


def purge_projection_run_history(
    session: Session,
    *,
    cutoff: datetime,
    statuses: Sequence[str] | None = None,
    project_id: uuid.UUID | None = None,
    tenant_id: uuid.UUID | None = _UNSCOPED_TENANT,
    dry_run: bool = False,
    commit_batches: bool = False,
) -> int:
    """Delete (or count, with ``dry_run``) aged projection runs.

    Shared by the scheduled purge (unscoped) and the manual admin
    purge-history endpoint (project + tenant scoped, optional status
    filter). Terminal runs age on ``completed_at``; stuck ``running``
    rows age on ``started_at``. The newest run per
    (tenant, source_asset_kind, source_asset_id, projector_id) is always
    protected regardless of any status filter, so completeness'
    latest-run-per-asset read never loses its newest row.

    Every deleted run makes Postgres probe the fourteen tables that
    reference it, so deletes go in ``PROJECTION_RUN_PURGE_BATCH`` slices,
    each re-checking the age and newest-run guards. ``commit_batches``
    commits each slice (the scheduled purge), so a backlog drains across
    bounded transactions instead of one statement that outlives its timeout
    and rolls everything back.
    """
    filters = _projection_run_purge_filters(
        cutoff=cutoff,
        statuses=statuses,
        project_id=project_id,
        tenant_id=tenant_id,
    )
    if dry_run:
        count_stmt = sa.select(sa.func.count()).select_from(OntologyProjectionRun).where(*filters)
        return int(session.scalar(count_stmt) or 0)
    candidate_ids = list(
        session.scalars(
            sa.select(col(OntologyProjectionRun.id))
            .where(*filters)
            .order_by(col(OntologyProjectionRun.id))
        )
    )
    deleted = 0
    for start in range(0, len(candidate_ids), PROJECTION_RUN_PURGE_BATCH):
        batch = candidate_ids[start : start + PROJECTION_RUN_PURGE_BATCH]
        result = cast(
            CursorResult[Any],
            session.execute(
                sa.delete(OntologyProjectionRun).where(
                    col(OntologyProjectionRun.id).in_(batch),
                    *filters,
                )
            ),
        )
        deleted += int(result.rowcount or 0)
        if commit_batches:
            session.commit()
    return deleted


def _newer_run_exists(*, null_tenant: bool) -> Any:
    """A newer run of the same (tenant, asset, projector) exists.

    The tenant arm is a plain equality or ``IS NULL`` so the probe seeks
    ``ix_ontology_projection_runs_source``; ``IS NOT DISTINCT FROM`` cannot,
    and sends every probe through the projector index instead, which
    reads many times more buffers.
    """

    newer = aliased(OntologyProjectionRun, name="newer_projection_run")
    same_tenant = (
        col(newer.tenant_id).is_(None)
        if null_tenant
        else col(newer.tenant_id) == col(OntologyProjectionRun.tenant_id)
    )
    return sa.exists(
        sa.select(sa.literal(1)).where(
            same_tenant,
            col(newer.source_asset_kind) == col(OntologyProjectionRun.source_asset_kind),
            col(newer.source_asset_id) == col(OntologyProjectionRun.source_asset_id),
            col(newer.projector_id) == col(OntologyProjectionRun.projector_id),
            sa.tuple_(col(newer.started_at), col(newer.id))
            > sa.tuple_(
                col(OntologyProjectionRun.started_at),
                col(OntologyProjectionRun.id),
            ),
        )
    )


def _projection_run_purge_filters(
    *,
    cutoff: datetime,
    statuses: Sequence[str] | None,
    project_id: uuid.UUID | None,
    tenant_id: uuid.UUID | None,
) -> list[Any]:
    """Age, scope, and newest-run guards shared by count and delete."""

    run_tenant = col(OntologyProjectionRun.tenant_id)
    has_newer_run = sa.or_(
        sa.and_(run_tenant.is_not(None), _newer_run_exists(null_tenant=False)),
        sa.and_(run_tenant.is_(None), _newer_run_exists(null_tenant=True)),
    )
    filters: list[Any] = [
        has_newer_run,
        sa.or_(
            sa.and_(
                col(OntologyProjectionRun.status).in_(tuple(PROJECTION_RUN_TERMINAL_STATUSES)),
                col(OntologyProjectionRun.completed_at) < cutoff,
            ),
            sa.and_(
                col(OntologyProjectionRun.status) == PROJECTION_RUN_STATUS_RUNNING,
                col(OntologyProjectionRun.started_at) < cutoff,
            ),
        ),
    ]
    if statuses is not None:
        filters.append(col(OntologyProjectionRun.status).in_(tuple(statuses)))
    if project_id is not None:
        filters.append(col(OntologyProjectionRun.project_id) == project_id)
    if tenant_id is not _UNSCOPED_TENANT:
        if tenant_id is None:
            filters.append(col(OntologyProjectionRun.tenant_id).is_(None))
        else:
            filters.append(col(OntologyProjectionRun.tenant_id) == tenant_id)
    return filters


def purge_expired_domain_events(session: Session, *, cutoff: datetime) -> int:
    """Delete domain events past the window (audit_log is untouched)."""
    result = cast(
        CursorResult[Any],
        session.execute(sa.delete(DomainEvent).where(col(DomainEvent.emitted_at) < cutoff)),
    )
    return int(result.rowcount or 0)


def purge_resolved_raw_observations(session: Session, *, cutoff: datetime) -> int:
    """Delete resolved raw observations past the window.

    Unresolved rows are the triage queue (and the parked parse-failure
    payloads), so anything not ``resolved`` survives at any age.
    ``updated_at`` approximates resolution time, which is strictly more
    conservative than row-creation age.
    """
    result = cast(
        CursorResult[Any],
        session.execute(
            sa.delete(OntologyRawObservation).where(
                col(OntologyRawObservation.resolution_status) == RESOLUTION_RESOLVED,
                col(OntologyRawObservation.updated_at) < cutoff,
            )
        ),
    )
    return int(result.rowcount or 0)


def purge_orphaned_asset_graph_executions(session: Session, *, cutoff: datetime) -> int:
    """Delete document-partitioned executions whose document row is gone.

    Only asset keys on the ``documents`` partition dimension are
    considered — other dimensions (datatables, network mappings, ...)
    key their partitions on different tables and must never match the
    orphan check. A document that is merely soft-deleted still has a
    row, so its executions survive until the document retention purge
    hard-deletes it (preserving the freshness ledger across restores).
    Dead-letter orphans are kept for the retention window as failure
    evidence; every other orphan status is queue garbage and goes on the
    first tick after the document row disappears.
    """
    document_asset_keys = document_partitioned_asset_keys()
    if not document_asset_keys:
        return 0
    document_exists = sa.exists(
        sa.select(col(Document.id)).where(
            sa.cast(col(Document.id), sa.Text) == col(AssetGraphExecution.partition_key)
        )
    )
    dead_lettered_before_cutoff = (
        sa.func.coalesce(
            col(AssetGraphExecution.dead_lettered_at),
            col(AssetGraphExecution.updated_at),
        )
        < cutoff
    )
    result = cast(
        CursorResult[Any],
        session.execute(
            sa.delete(AssetGraphExecution).where(
                col(AssetGraphExecution.asset_key).in_(sorted(document_asset_keys)),
                col(AssetGraphExecution.partition_key).is_not(None),
                ~document_exists,
                sa.or_(
                    col(AssetGraphExecution.status) != AssetGraphExecutionStatus.DEAD_LETTER,
                    dead_lettered_before_cutoff,
                ),
            )
        ),
    )
    return int(result.rowcount or 0)


def purge_terminal_extraction_batches(session: Session, *, cutoff: datetime) -> int:
    """Delete terminal extraction batches past the window.

    Child ``ontology_extraction_batch_documents`` rows are removed by
    the FK's ``ON DELETE CASCADE``. Non-terminal batches (queued,
    running, paused) survive at any age — they are live work.
    """
    terminal_at = sa.func.coalesce(
        col(OntologyExtractionBatch.completed_at),
        col(OntologyExtractionBatch.updated_at),
    )
    result = cast(
        CursorResult[Any],
        session.execute(
            sa.delete(OntologyExtractionBatch).where(
                col(OntologyExtractionBatch.status).in_(tuple(BATCH_TERMINAL_STATUSES)),
                terminal_at < cutoff,
            )
        ),
    )
    return int(result.rowcount or 0)


def document_partitioned_asset_keys() -> frozenset[str]:
    """Asset keys whose partition dimension is the documents table.

    Derived from the asset registry rather than hardcoded so a new
    document-partitioned asset is covered automatically. Imported
    lazily to keep this task module free of asset-graph import cycles.
    """
    from backend.modules.asset_graph.assets import ensure_asset_registrations
    from backend.modules.asset_graph.core.dynamic_partitions import DynamicPartitionsSpec
    from backend.modules.asset_graph.core.registry import all_assets

    ensure_asset_registrations()
    return frozenset(
        definition.key
        for definition in all_assets()
        if isinstance(definition.partitions, DynamicPartitionsSpec)
        and definition.partitions.name == "documents"
    )


def _window_cutoff(now: datetime, retention_days: int) -> datetime | None:
    """The cutoff for a retention window, or None when disabled (<= 0)."""
    if retention_days <= 0:
        return None
    return now - timedelta(days=retention_days)


def _iso_or_none(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None
