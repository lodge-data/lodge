"""Persistent execution-state helpers for asset graph dispatch."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Mapping, Optional

from sqlalchemy import ColumnElement, case
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.models.assets.graph_executions import (
    AssetGraphExecution,
    AssetGraphExecutionStatus,
)
from backend.modules.asset_graph.core.types import AssetKey
from backend.modules.asset_graph.dispatch.execution_freshness import (
    MANUAL_ONTOLOGY_RETRY_SOURCES as MANUAL_ONTOLOGY_RETRY_SOURCES,
)
from backend.modules.asset_graph.dispatch.execution_freshness import (
    ONTOLOGY_FAST_RECOVERY_SOURCES as ONTOLOGY_FAST_RECOVERY_SOURCES,
)
from backend.modules.asset_graph.dispatch.execution_freshness import (
    ONTOLOGY_RETRY_LEAF_ASSETS as ONTOLOGY_RETRY_LEAF_ASSETS,
)
from backend.modules.asset_graph.dispatch.execution_freshness import (
    ONTOLOGY_RETRY_STALE_RUNNING_TIMEOUT as ONTOLOGY_RETRY_STALE_RUNNING_TIMEOUT,
)
from backend.modules.asset_graph.dispatch.execution_freshness import (
    SENSOR_ONTOLOGY_RETRY_SOURCE as SENSOR_ONTOLOGY_RETRY_SOURCE,
)
from backend.modules.asset_graph.dispatch.execution_freshness import (
    STALE_RUNNING_TIMEOUT as STALE_RUNNING_TIMEOUT,
)
from backend.modules.asset_graph.dispatch.execution_freshness import (
    aware_datetime as aware_datetime,
)
from backend.modules.asset_graph.dispatch.execution_freshness import (
    is_stale_running_execution as is_stale_running_execution,
)
from backend.modules.asset_graph.dispatch.execution_lock import (
    execution_dedupe_key,
    lock_execution_dedupe,
)
from backend.modules.asset_graph.dispatch.fair_pick import (
    FAIR_WINDOW_FACTOR,
    fair_pick,
    interactive_first,
)
from backend.modules.asset_graph.dispatch.pending import remember_pending_trigger
from backend.modules.asset_graph.runtime.runner import (
    AssetRunResult,
    MaterializationRunResult,
    RunStatus,
)
from backend.modules.ontology.tabular_mapping.graph_refresh_dependency import (
    graph_refresh_dependencies_ready,
)

DEFAULT_LOOKBACK = timedelta(hours=1)
DEFAULT_EVENT_LIMIT = 1000
DEFAULT_PARTITION_CAP = 5
DEFAULT_RETRY_LIMIT = 10
DEFAULT_MAX_ATTEMPTS = 3
RETRY_BACKOFF = timedelta(minutes=5)
RETRY_PRIORITY_ASSETS = frozenset(
    {"tabular_ontology", "tabular_agent_entities", "network_graph_binary_artifact"}
)


@dataclass(frozen=True)
class SensorDispatchResult:
    """Stats for one sensor dispatch tick."""

    events_scanned: int
    distinct_verbs: int
    triggered_keys: tuple[AssetKey, ...]
    unregistered_dropped: tuple[AssetKey, ...]
    run: Optional[MaterializationRunResult]


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def execution_partition_key(row: AssetRunResult, fallback: Optional[str]) -> Optional[str]:
    if fallback is not None:
        return fallback
    return None


def is_retry_priority_execution(row: AssetGraphExecution) -> bool:
    return row.asset_key in RETRY_PRIORITY_ASSETS


def retry_include_upstream(row: AssetGraphExecution) -> bool:
    """Queued ontology border work executes without rerunning upstream assets."""

    if row.source in ONTOLOGY_FAST_RECOVERY_SOURCES and row.asset_key in ONTOLOGY_RETRY_LEAF_ASSETS:
        return False
    return True


def upsert_execution_status(
    session: Session,
    *,
    asset_key: AssetKey,
    partition_key: Optional[str],
    source: str,
    status: str,
    now: datetime,
    tenant_id: Optional[uuid.UUID],
    error: Optional[str] = None,
    trigger_event_at: Optional[datetime] = None,
) -> AssetGraphExecution:
    dedupe_key = execution_dedupe_key(asset_key, partition_key, tenant_id)
    row = session.execute(
        select(AssetGraphExecution).where(col(AssetGraphExecution.dedupe_key) == dedupe_key)
    ).scalar_one_or_none()
    if row is None:
        row = AssetGraphExecution(
            project_branch_id=current_project_branch_id(),
            asset_key=asset_key,
            partition_key=partition_key,
            dedupe_key=dedupe_key,
            max_attempts=DEFAULT_MAX_ATTEMPTS,
            source=source,
            tenant_id=tenant_id,
        )
    row.status = status
    row.source = source
    row.last_error = error
    if status == AssetGraphExecutionStatus.RUNNING:
        row.pending_trigger_event_at = None
        row.cancel_requested_at = None
        row.stage = None
        row.rows_processed = 0
        row.rows_total = 0
        row.telemetry = {}
        row.last_started_at = now
        row.last_finished_at = None
        row.dead_lettered_at = None
    elif status in {
        AssetGraphExecutionStatus.QUEUED,
        AssetGraphExecutionStatus.SUCCEEDED,
        AssetGraphExecutionStatus.DEAD_LETTER,
        AssetGraphExecutionStatus.CANCELLED,
    }:
        row.last_finished_at = now
    if status == AssetGraphExecutionStatus.SUCCEEDED and trigger_event_at is not None:
        row.last_trigger_event_at = trigger_event_at
    if status == AssetGraphExecutionStatus.QUEUED:
        row.cancel_requested_at = None
        row.next_attempt_at = now + RETRY_BACKOFF
        row.dead_lettered_at = None
    elif status == AssetGraphExecutionStatus.DEAD_LETTER:
        row.dead_lettered_at = now
    elif status == AssetGraphExecutionStatus.SUCCEEDED:
        row.cancel_requested_at = None
        row.dead_lettered_at = None
    elif status == AssetGraphExecutionStatus.CANCELLED:
        row.dead_lettered_at = None
    session.add(row)
    return row


def mark_execution_running(
    session: Session,
    *,
    req,
    source: str,
    now: datetime,
    tenant_id: Optional[uuid.UUID],
) -> AssetGraphExecution:
    return upsert_execution_status(
        session,
        asset_key=req.asset_key,
        partition_key=req.partition_key,
        source=source,
        status=AssetGraphExecutionStatus.RUNNING,
        now=now,
        tenant_id=tenant_id,
    )


def defer_sensor_execution(
    session: Session,
    *,
    req,
    now: datetime,
    tenant_id: Optional[uuid.UUID],
    event_emitted_at: Optional[datetime] = None,
) -> bool:
    dedupe_key = execution_dedupe_key(req.asset_key, req.partition_key, tenant_id)
    lock_execution_dedupe(session, dedupe_key)
    row = session.execute(
        select(AssetGraphExecution)
        .where(col(AssetGraphExecution.dedupe_key) == dedupe_key)
        .with_for_update()
    ).scalar_one_or_none()
    if row is None:
        return False
    if row.status == AssetGraphExecutionStatus.RUNNING:
        if not is_stale_running_execution(row, now=now):
            if event_emitted_at is not None:
                remember_pending_trigger(row, event_emitted_at)
                session.add(row)
            return True
        row.status = AssetGraphExecutionStatus.QUEUED
        row.last_error = "stale running execution was re-queued"
        row.next_attempt_at = now
        row.last_finished_at = now
        row.dead_lettered_at = None
        session.add(row)
        return False
    if row.status == AssetGraphExecutionStatus.DEAD_LETTER:
        return True
    if row.status == AssetGraphExecutionStatus.CANCELLED:
        return True
    if row.status == AssetGraphExecutionStatus.SUCCEEDED:
        if event_emitted_at is None:
            return True
        last_processed_event_at = row.last_trigger_event_at or row.last_finished_at
        if last_processed_event_at is None:
            return True
        if aware_datetime(last_processed_event_at) >= aware_datetime(event_emitted_at):
            return True
    if row.status != AssetGraphExecutionStatus.QUEUED:
        return False
    next_attempt_at = row.next_attempt_at
    if next_attempt_at is None:
        return False
    next_attempt_at = aware_datetime(next_attempt_at)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    return next_attempt_at > now


def record_execution_results(
    session: Session,
    *,
    run: MaterializationRunResult,
    source: str,
    partition_keys: Optional[Mapping[AssetKey, str]],
    now: datetime,
    tenant_id: Optional[uuid.UUID],
    trigger_event_at: Optional[datetime] = None,
) -> None:
    partition_map = partition_keys or {}
    for result in run.per_asset:
        partition_key = execution_partition_key(result, partition_map.get(result.key))
        if result.status == RunStatus.SUCCESS:
            if _execution_cancelled(
                session,
                asset_key=result.key,
                partition_key=partition_key,
                tenant_id=tenant_id,
            ):
                continue
            upsert_execution_status(
                session,
                asset_key=result.key,
                partition_key=partition_key,
                source=source,
                status=AssetGraphExecutionStatus.SUCCEEDED,
                now=now,
                tenant_id=tenant_id,
                trigger_event_at=trigger_event_at,
            )
        elif result.status == RunStatus.FAILED:
            if _execution_cancelled(
                session,
                asset_key=result.key,
                partition_key=partition_key,
                tenant_id=tenant_id,
            ):
                continue
            upsert_execution_status(
                session,
                asset_key=result.key,
                partition_key=partition_key,
                source=source,
                status=AssetGraphExecutionStatus.QUEUED,
                now=now,
                tenant_id=tenant_id,
                error=result.error,
            )
        elif result.status == RunStatus.SKIPPED_UPSTREAM_FAILED:
            if _execution_cancelled(
                session,
                asset_key=result.key,
                partition_key=partition_key,
                tenant_id=tenant_id,
            ):
                continue
            upsert_execution_status(
                session,
                asset_key=result.key,
                partition_key=partition_key,
                source=source,
                status=AssetGraphExecutionStatus.QUEUED,
                now=now,
                tenant_id=tenant_id,
                error=result.error,
            )
        elif result.status == RunStatus.CANCELLED:
            upsert_execution_status(
                session,
                asset_key=result.key,
                partition_key=partition_key,
                source=source,
                status=AssetGraphExecutionStatus.CANCELLED,
                now=now,
                tenant_id=tenant_id,
                error=result.error,
            )


def _execution_cancelled(
    session: Session,
    *,
    asset_key: AssetKey,
    partition_key: Optional[str],
    tenant_id: Optional[uuid.UUID],
) -> bool:
    """Read cancellation state fresh before a failed run can be requeued."""
    dedupe_key = execution_dedupe_key(asset_key, partition_key, tenant_id)
    row = session.execute(
        select(AssetGraphExecution)
        .where(col(AssetGraphExecution.dedupe_key) == dedupe_key)
        .execution_options(populate_existing=True)
        .with_for_update()
    ).scalar_one_or_none()
    return bool(
        row is not None
        and (
            row.cancel_requested_at is not None or row.status == AssetGraphExecutionStatus.CANCELLED
        )
    )


def run_post_execution_ontology_audits(
    session: Session,
    *,
    run: MaterializationRunResult,
    partition_keys: Optional[Mapping[AssetKey, str]],
    tenant_id: Optional[uuid.UUID],
) -> None:
    _ = session, run, partition_keys, tenant_id


def _due(now: datetime) -> tuple[ColumnElement[bool], ...]:
    """A queued row whose retry time has come and whose inputs are ready."""

    return (
        col(AssetGraphExecution.status) == AssetGraphExecutionStatus.QUEUED,
        col(AssetGraphExecution.next_attempt_at) <= now,
        graph_refresh_dependencies_ready(),
    )


def due_retry_rows(
    session: Session,
    *,
    now: datetime,
    limit: int,
    exclude_ids: set[uuid.UUID],
    priority: Optional[bool],
    lock: bool = True,
) -> list[AssetGraphExecution]:
    if limit <= 0:
        return []
    stmt = (
        select(AssetGraphExecution)
        .where(*_due(now))
        .order_by(
            case(
                (col(AssetGraphExecution.asset_key).in_(RETRY_PRIORITY_ASSETS), 0),
                else_=1,
            ),
            col(AssetGraphExecution.next_attempt_at).asc(),
            col(AssetGraphExecution.created_at).asc(),
            col(AssetGraphExecution.id).asc(),
        )
        .limit(limit * FAIR_WINDOW_FACTOR)
    )
    if lock:
        stmt = stmt.with_for_update(skip_locked=True)
    if priority is True:
        stmt = stmt.where(col(AssetGraphExecution.asset_key).in_(RETRY_PRIORITY_ASSETS))
    elif priority is False:
        stmt = stmt.where(col(AssetGraphExecution.asset_key).notin_(RETRY_PRIORITY_ASSETS))
    if exclude_ids:
        stmt = stmt.where(col(AssetGraphExecution.id).notin_(exclude_ids))
    due = list(session.execute(stmt).scalars().all())
    return fair_pick(session, due, limit=limit, priority_assets=RETRY_PRIORITY_ASSETS)


def claim_planned_row(
    session: Session,
    row_id: uuid.UUID,
    *,
    now: datetime,
) -> Optional[AssetGraphExecution]:
    """Lock a planned row for its run, if it is still queued and due.

    ``None`` when another drain holds or already ran it, or it was cancelled,
    rescheduled or stopped being ready while it waited its turn.
    """
    return session.execute(
        select(AssetGraphExecution)
        .where(col(AssetGraphExecution.id) == row_id)
        .where(*_due(now))
        .with_for_update(skip_locked=True)
        .execution_options(populate_existing=True)
    ).scalar_one_or_none()


def next_retry_rows(
    session: Session,
    *,
    now: datetime,
    limit: int,
) -> list[AssetGraphExecution]:
    if limit <= 0:
        return []

    running_candidates = list(
        session.execute(
            select(AssetGraphExecution)
            .where(col(AssetGraphExecution.status) == AssetGraphExecutionStatus.RUNNING)
            .where(graph_refresh_dependencies_ready())
            .where(
                col(AssetGraphExecution.last_started_at)
                <= now - ONTOLOGY_RETRY_STALE_RUNNING_TIMEOUT
            )
            .order_by(col(AssetGraphExecution.last_started_at).asc())
        )
        .scalars()
        .all()
    )
    stale_running = [row for row in running_candidates if is_stale_running_execution(row, now=now)]
    for row in stale_running:
        row.status = AssetGraphExecutionStatus.QUEUED
        row.last_error = "stale running execution was re-queued"
        row.next_attempt_at = now
        row.last_finished_at = now
        row.dead_lettered_at = None
        session.add(row)
    if stale_running:
        session.commit()

    stale_running.sort(
        key=lambda row: (
            0 if is_retry_priority_execution(row) else 1,
            aware_datetime(row.last_started_at or row.updated_at or row.created_at or now),
            str(row.id),
        )
    )
    if len(stale_running) >= limit:
        return stale_running[:limit]

    stale_ids = {row.id for row in stale_running}
    remaining = limit - len(stale_running)
    priority_limit = remaining if remaining <= 1 else max(1, remaining // 2)
    priority_rows = due_retry_rows(
        session,
        now=now,
        limit=priority_limit,
        exclude_ids=stale_ids,
        priority=True,
    )

    selected_ids = {*stale_ids, *(row.id for row in priority_rows)}
    nonpriority_limit = remaining - len(priority_rows)
    nonpriority_rows = due_retry_rows(
        session,
        now=now,
        limit=nonpriority_limit,
        exclude_ids=selected_ids,
        priority=False,
    )
    selected_ids.update(row.id for row in nonpriority_rows)

    selected = [*stale_running, *priority_rows, *nonpriority_rows]
    fill_limit = limit - len(selected)
    if fill_limit <= 0:
        return interactive_first(selected)

    fill_rows = due_retry_rows(
        session,
        now=now,
        limit=fill_limit,
        exclude_ids=selected_ids,
        priority=None,
    )
    return interactive_first([*selected, *fill_rows])


def has_due_retry_rows(session: Session, *, now: datetime) -> bool:
    running_candidates = (
        session.execute(
            select(AssetGraphExecution)
            .where(col(AssetGraphExecution.status) == AssetGraphExecutionStatus.RUNNING)
            .where(graph_refresh_dependencies_ready())
            .where(
                col(AssetGraphExecution.last_started_at)
                <= now - ONTOLOGY_RETRY_STALE_RUNNING_TIMEOUT
            )
        )
        .scalars()
        .all()
    )
    if any(is_stale_running_execution(row, now=now) for row in running_candidates):
        return True
    return (
        session.execute(select(AssetGraphExecution.id).where(*_due(now)).limit(1)).first()
        is not None
    )
