"""Sensor-event dispatch tick for the asset graph runtime."""

from __future__ import annotations

import inspect
import logging
import uuid
from collections.abc import Iterable
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlmodel import Session, col, select

from backend.core.middleware.tenant_context import tenant_scope
from backend.models.assets.graph_executions import AssetGraphExecution, AssetGraphExecutionStatus
from backend.models.events.domain_events import DomainEvent
from backend.modules.asset_graph.core.graph import AssetCycleError, UnresolvedDepError, build_graph
from backend.modules.asset_graph.core.registry import all_assets
from backend.modules.asset_graph.core.types import AssetKey
from backend.modules.asset_graph.dispatch.execution_lock import execution_dedupe_key
from backend.modules.asset_graph.dispatch.pending import promote_pending_trigger
from backend.modules.asset_graph.dispatch.retry import (
    dispatch_post_commit_materializations,
    drain_retry_queue,
    merge_run_results,
)
from backend.modules.asset_graph.dispatch.single import (
    dispatch_single_asset,
    enqueue_asset_execution,
)
from backend.modules.asset_graph.dispatch.status import (
    DEFAULT_EVENT_LIMIT,
    DEFAULT_LOOKBACK,
    DEFAULT_PARTITION_CAP,
    ONTOLOGY_RETRY_LEAF_ASSETS,
    SENSOR_ONTOLOGY_RETRY_SOURCE,
    SensorDispatchResult,
    aware_datetime,
    defer_sensor_execution,
    mark_execution_running,
    record_execution_results,
    run_post_execution_ontology_audits,
    utcnow,
)
from backend.modules.asset_graph.sensors import (
    SensorDefinition,
    SensorDispatchRequest,
    all_sensors,
    matches,
)

logger = logging.getLogger(__name__)


def _dispatch_committed_materializations(session: Session) -> None:
    """Compatibility seam for callers/tests; the retry path uses the same helper."""

    dispatch_post_commit_materializations(session)


def recent_events(
    session: Session,
    *,
    since: datetime,
    limit: int,
) -> tuple[DomainEvent, ...]:
    """Recent events in deterministic order."""
    stmt = (
        select(DomainEvent)
        .where(col(DomainEvent.emitted_at) >= since)
        .order_by(col(DomainEvent.emitted_at).asc(), col(DomainEvent.id).asc())
        .limit(limit)
    )
    return tuple(session.scalars(stmt).all())


def call_sensor_handler(
    sensor_defn: SensorDefinition,
    *,
    event: DomainEvent,
    session: Session,
) -> object:
    """Invoke a sensor handler with the richest supported context."""
    handler = sensor_defn.handler
    if handler is None:
        return None
    params = inspect.signature(handler).parameters
    if any(param.kind == inspect.Parameter.VAR_KEYWORD for param in params.values()):
        return handler(event=event, session=session)
    kwargs: dict[str, object] = {}
    if "event" in params:
        kwargs["event"] = event
    if "session" in params:
        kwargs["session"] = session
    return handler(**kwargs)


def requests_for_event(
    session: Session,
    event: DomainEvent,
    sensors: tuple[SensorDefinition, ...],
) -> tuple[SensorDispatchRequest, ...]:
    requests: list[SensorDispatchRequest] = []
    for sensor_defn in sensors:
        if not matches(event.verb, sensor_defn.verb_patterns):
            continue
        raw = call_sensor_handler(sensor_defn, event=event, session=session)
        if raw is None:
            requests.extend(
                SensorDispatchRequest(asset_key=target) for target in sorted(sensor_defn.targets)
            )
            continue
        if isinstance(raw, SensorDispatchRequest):
            requests.append(raw)
            continue
        if not isinstance(raw, Iterable) or isinstance(raw, (str, bytes)):
            raise TypeError(
                f"sensor {sensor_defn.name!r} returned unsupported dispatch payload "
                f"{type(raw).__name__}"
            )
        for item in raw:
            if not isinstance(item, SensorDispatchRequest):
                raise TypeError(
                    f"sensor {sensor_defn.name!r} returned unsupported dispatch item "
                    f"{type(item).__name__}"
                )
            requests.append(item)
    return tuple(requests)


def _queue_ontology_sensor_request(
    session: Session,
    *,
    req: SensorDispatchRequest,
    tenant_id: Optional[uuid.UUID],
    now: datetime,
    event_emitted_at: datetime,
) -> bool:
    """Queue an ontology leaf request. True only when an execution was queued."""

    if defer_sensor_execution(
        session,
        req=req,
        now=now,
        tenant_id=tenant_id,
        event_emitted_at=event_emitted_at,
    ):
        return False
    execution = enqueue_asset_execution(
        session,
        req.asset_key,
        partition_key=req.partition_key,
        source=SENSOR_ONTOLOGY_RETRY_SOURCE,
        tenant_id=tenant_id,
        now=now,
    )
    execution.last_trigger_event_at = event_emitted_at
    session.add(execution)
    session.commit()
    return True


def _drop_processed(
    session: Session,
    requests: list[tuple[SensorDispatchRequest, Optional[uuid.UUID], datetime]],
) -> list[tuple[SensorDispatchRequest, Optional[uuid.UUID], datetime]]:
    """Leave out requests whose event a succeeded execution already processed.

    One read for the whole tick, so the hour of events every tick rescans does
    not cost a lock and a commit each. ``defer_sensor_execution`` still makes
    the locked decision for every request that remains.
    """

    if not requests:
        return requests
    keys = [
        execution_dedupe_key(req.asset_key, req.partition_key, tenant_id)
        for req, tenant_id, _at in requests
    ]
    processed_until = {
        row.dedupe_key: aware_datetime(row.last_trigger_event_at)
        for row in session.exec(
            select(AssetGraphExecution)
            .where(col(AssetGraphExecution.dedupe_key).in_(set(keys)))
            .where(col(AssetGraphExecution.status) == AssetGraphExecutionStatus.SUCCEEDED)
        ).all()
        if row.last_trigger_event_at is not None
    }
    return [
        item
        for key, item in zip(keys, requests, strict=True)
        if key not in processed_until or processed_until[key] < aware_datetime(item[2])
    ]


def dispatch_sensor_triggered_assets(
    session: Session,
    *,
    lookback: timedelta = DEFAULT_LOOKBACK,
    event_limit: int = DEFAULT_EVENT_LIMIT,
    partition_cap: int = DEFAULT_PARTITION_CAP,
    now: Optional[datetime] = None,
) -> SensorDispatchResult:
    """Run the sensor to asset-runtime tick."""
    if now is None:
        now = datetime.now(timezone.utc)
    since = now - lookback
    # Retry draining is bounded; a backlog or repeatedly failing row must not
    # starve newly emitted events from this tick's scan.
    retry_runs = drain_retry_queue(session, now=now)

    events = recent_events(session, since=since, limit=event_limit)
    events_scanned = len(events)
    verbs = {event.verb for event in events if event.verb}
    if not verbs:
        session.rollback()
        return SensorDispatchResult(
            events_scanned=events_scanned,
            distinct_verbs=0,
            triggered_keys=(),
            unregistered_dropped=(),
            run=merge_run_results(retry_runs),
        )

    sensor_defs = all_sensors()
    request_items: list[
        tuple[SensorDispatchRequest, Optional[uuid.UUID], Optional[str], datetime]
    ] = []
    for event in events:
        request_items.extend(
            (
                req,
                event.tenant_id,
                str(event.asset_id) if event.asset_id is not None else None,
                aware_datetime(event.emitted_at),
            )
            for req in requests_for_event(session, event, sensor_defs)
        )

    triggered_all = tuple(
        sorted({req.asset_key for req, _tenant_id, _asset_id, _emitted_at in request_items})
    )
    if not triggered_all:
        session.rollback()
        return SensorDispatchResult(
            events_scanned=events_scanned,
            distinct_verbs=len(verbs),
            triggered_keys=(),
            unregistered_dropped=(),
            run=merge_run_results(retry_runs),
        )

    registered = {defn.key for defn in all_assets()}
    if not registered:
        session.rollback()
        return SensorDispatchResult(
            events_scanned=events_scanned,
            distinct_verbs=len(verbs),
            triggered_keys=triggered_all,
            unregistered_dropped=triggered_all,
            run=merge_run_results(retry_runs),
        )

    triggered = tuple(k for k in triggered_all if k in registered)
    dropped = tuple(k for k in triggered_all if k not in registered)
    if dropped:
        logger.info(
            "Sensor dispatch: dropping %d unregistered target(s): %s",
            len(dropped),
            sorted(dropped),
        )
    if not triggered:
        session.rollback()
        return SensorDispatchResult(
            events_scanned=events_scanned,
            distinct_verbs=len(verbs),
            triggered_keys=triggered_all,
            unregistered_dropped=dropped,
            run=merge_run_results(retry_runs),
        )

    try:
        graph = build_graph(all_assets())
    except (AssetCycleError, UnresolvedDepError) as exc:
        logger.warning("Sensor dispatch: aborted, asset graph build failed: %s", exc)
        session.rollback()
        return SensorDispatchResult(
            events_scanned=events_scanned,
            distinct_verbs=len(verbs),
            triggered_keys=triggered_all,
            unregistered_dropped=dropped,
            run=merge_run_results(retry_runs),
        )

    request_map: dict[
        tuple[AssetKey, Optional[str], bool, Optional[uuid.UUID]],
        tuple[SensorDispatchRequest, Optional[uuid.UUID], datetime],
    ] = {}
    for req, tenant_id, event_asset_id, event_emitted_at in request_items:
        if req.asset_key not in registered:
            continue
        partition_key = req.partition_key
        if partition_key is None and graph.defs[req.asset_key].partitions is not None:
            if event_asset_id is None:
                continue
            partition_key = event_asset_id
        effective_req = SensorDispatchRequest(
            asset_key=req.asset_key,
            partition_key=partition_key,
            include_upstream=req.include_upstream,
            metadata=dict(req.metadata or {}),
        )
        marker = (
            effective_req.asset_key,
            effective_req.partition_key,
            effective_req.include_upstream,
            tenant_id,
        )
        existing = request_map.get(marker)
        if existing is None or event_emitted_at > existing[2]:
            request_map[marker] = (effective_req, tenant_id, event_emitted_at)

    requests = sorted(
        request_map.values(),
        key=lambda item: (
            item[2],
            item[0].asset_key,
            item[0].partition_key or "",
            str(item[1] or ""),
        ),
    )

    # The cap bounds the partitioned work one tick starts. Requests whose
    # event an execution already processed are skipped without counting:
    # the lookback holds every event of the last hour, and if those
    # counted, a project with more mapped tables than the cap would not reach
    # its newest upload until the 15-minute freshness sweep.
    requests = _drop_processed(session, requests)
    partitioned_dispatched = 0
    per_run = list(retry_runs)
    executed: set[tuple[AssetKey, Optional[str], Optional[uuid.UUID]]] = set()
    try:
        for req, tenant_id, event_emitted_at in requests:
            if (req.asset_key, req.partition_key, tenant_id) in executed:
                continue
            partitioned = req.partition_key is not None
            if partitioned and partitioned_dispatched >= partition_cap:
                continue
            if req.asset_key in ONTOLOGY_RETRY_LEAF_ASSETS:
                queued = _queue_ontology_sensor_request(
                    session,
                    req=req,
                    tenant_id=tenant_id,
                    now=now,
                    event_emitted_at=event_emitted_at,
                )
                partitioned_dispatched += partitioned and queued
                continue
            if defer_sensor_execution(
                session,
                req=req,
                now=now,
                tenant_id=tenant_id,
                event_emitted_at=event_emitted_at,
            ):
                session.commit()
                continue
            partitioned_dispatched += partitioned
            execution = mark_execution_running(
                session,
                req=req,
                source="sensor",
                now=now,
                tenant_id=tenant_id,
            )
            session.commit()
            with tenant_scope(tenant_id):
                run = dispatch_single_asset(
                    session,
                    req.asset_key,
                    partition_key=req.partition_key,
                    now=now,
                    include_upstream=req.include_upstream,
                    metadata={
                        **dict(req.metadata or {}),
                        "asset_graph_execution_id": str(execution.id),
                    },
                    _graph=graph,
                )
            finished_at = utcnow()
            partition_map = (
                {row.key: req.partition_key for row in run.per_asset}
                if req.partition_key is not None
                else None
            )
            record_execution_results(
                session,
                run=run,
                source="sensor",
                partition_keys=partition_map,
                now=finished_at,
                tenant_id=tenant_id,
                trigger_event_at=event_emitted_at,
            )
            current_execution = session.get(AssetGraphExecution, execution.id)
            if current_execution is not None:
                promote_pending_trigger(
                    session,
                    row=current_execution,
                    now=finished_at,
                )
            run_post_execution_ontology_audits(
                session,
                run=run,
                partition_keys=partition_map,
                tenant_id=tenant_id,
            )
            per_run.append(run)

            target_partitions = graph.defs[req.asset_key].partitions
            for asset_result in run.per_asset:
                result_partitions = graph.defs[asset_result.key].partitions
                result_partition_key = (
                    req.partition_key
                    if req.partition_key is not None and result_partitions == target_partitions
                    else None
                )
                executed.add((asset_result.key, result_partition_key, tenant_id))
            session.commit()
            _dispatch_committed_materializations(session)
    except Exception:
        session.rollback()
        from backend.modules.asset_graph.assets.tabular_ontology import (
            POST_COMMIT_MATERIALIZATION_DISPATCHES,
        )
        from backend.modules.ontology.tabular_mapping.property_index_recovery import (
            POST_COMMIT_PROPERTY_INDEX_DISPATCHES,
        )

        session.info.pop(POST_COMMIT_PROPERTY_INDEX_DISPATCHES, None)
        session.info.pop(POST_COMMIT_MATERIALIZATION_DISPATCHES, None)
        raise

    return SensorDispatchResult(
        events_scanned=events_scanned,
        distinct_verbs=len(verbs),
        triggered_keys=triggered_all,
        unregistered_dropped=dropped,
        run=merge_run_results(per_run),
    )
