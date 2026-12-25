"""Single-asset asset graph dispatch helpers."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from math import ceil
from typing import Any, Mapping, Optional

from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.models.assets.graph_executions import (
    AssetGraphExecution,
    AssetGraphExecutionStatus,
)
from backend.modules.asset_graph.core.graph import (
    AssetCycleError,
    AssetGraph,
    UnresolvedDepError,
    build_graph,
)
from backend.modules.asset_graph.core.policies import (
    PolicyDecision,
    PolicyPlan,
    StaleReason,
)
from backend.modules.asset_graph.core.registry import all_assets
from backend.modules.asset_graph.core.types import AssetKey
from backend.modules.asset_graph.dispatch.drain_after_commit import (
    schedule_asset_graph_drain_after_commit,
)
from backend.modules.asset_graph.dispatch.execution_freshness import aware_datetime
from backend.modules.asset_graph.dispatch.execution_lock import (
    execution_dedupe_key,
    lock_execution_dedupe,
)
from backend.modules.asset_graph.dispatch.status import (
    DEFAULT_MAX_ATTEMPTS,
    is_stale_running_execution,
)
from backend.modules.asset_graph.runtime.deadline import GraphExecutionDeadline
from backend.modules.asset_graph.runtime.runner import MaterializationRunResult, run_plan


class UnknownPartitionKeyError(ValueError):
    """Raised when a caller supplies an unregistered dynamic partition key."""


def enqueue_asset_execution(
    session: Session,
    asset_key: AssetKey,
    *,
    partition_key: Optional[str] = None,
    source: str = "manual",
    tenant_id: Optional[uuid.UUID] = None,
    now: Optional[datetime] = None,
    not_before: Optional[datetime] = None,
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
) -> AssetGraphExecution:
    """Queue one asset execution for the sensor worker's retry drain.

    ``not_before`` holds a (re)queued row back until then, with one drain
    message timed for it. ``max_attempts`` is the retry budget of this queue
    cycle; every requeue sets it again, so a reduced budget never outlives the
    request that asked for it.
    """
    from backend.modules.asset_graph.core.dynamic_partitions import (
        DynamicPartitionsSpec,
        has_partition_key,
    )

    if now is None:
        now = datetime.now(timezone.utc)

    target_defn = next((defn for defn in all_assets() if defn.key == asset_key), None)
    if target_defn is None:
        from backend.modules.asset_graph.assets import ensure_asset_registrations

        ensure_asset_registrations()
        target_defn = next((defn for defn in all_assets() if defn.key == asset_key), None)
    if target_defn is None:
        raise ValueError(f"asset {asset_key!r} not registered")
    if partition_key is not None and isinstance(target_defn.partitions, DynamicPartitionsSpec):
        if not has_partition_key(session, target_defn.partitions, partition_key):
            raise UnknownPartitionKeyError(
                f"partition_key not registered for dimension {target_defn.partitions.name!r}"
            )

    dedupe_key = execution_dedupe_key(asset_key, partition_key, tenant_id)
    lock_execution_dedupe(session, dedupe_key)
    row = session.execute(
        select(AssetGraphExecution)
        .where(col(AssetGraphExecution.dedupe_key) == dedupe_key)
        .with_for_update()
    ).scalar_one_or_none()
    if row is None:
        row = AssetGraphExecution(
            project_branch_id=current_project_branch_id(),
            asset_key=asset_key,
            partition_key=partition_key,
            dedupe_key=dedupe_key,
            max_attempts=max_attempts,
            source=source,
            tenant_id=tenant_id,
        )

    if row.status != AssetGraphExecutionStatus.RUNNING or is_stale_running_execution(row, now=now):
        row.status = AssetGraphExecutionStatus.QUEUED
        row.attempts = 0
        row.last_started_at = None
        row.last_finished_at = None
        row.last_trigger_event_at = None
        row.pending_trigger_event_at = None
        row.last_error = None
        row.cancel_requested_at = None
        row.stage = None
        row.rows_processed = 0
        row.rows_total = 0
        row.telemetry = {}
        row.max_attempts = max_attempts
        row.next_attempt_at = not_before if not_before is not None and not_before > now else now
        row.debounce_started_at = None
        row.dead_lettered_at = None
        row.source = source
    session.add(row)
    # The row alone is invisible to a worker fleet that scales from zero on
    # broker messages; the drain message goes out once this commits, timed for
    # when the row is due so it does not wake a worker to a row that is not.
    wait = aware_datetime(row.next_attempt_at) - aware_datetime(now)
    delay_ms = max(0, ceil(wait.total_seconds() * 1000))
    schedule_asset_graph_drain_after_commit(session, delay_ms=delay_ms)
    return row


def dispatch_single_asset(
    session: Session,
    asset_key: AssetKey,
    *,
    partition_key: Optional[str] = None,
    now: Optional[datetime] = None,
    include_upstream: bool = True,
    metadata: Optional[Mapping[str, Any]] = None,
    _graph: Optional[AssetGraph] = None,
    deadline: GraphExecutionDeadline | None = None,
) -> MaterializationRunResult:
    """Materialize one asset on demand."""
    from backend.modules.asset_graph.core.dynamic_partitions import (
        DynamicPartitionsSpec,
        has_partition_key,
    )

    if asset_key not in {defn.key for defn in all_assets()}:
        from backend.modules.asset_graph.assets import ensure_asset_registrations

        ensure_asset_registrations()
    if asset_key not in {defn.key for defn in all_assets()}:
        raise ValueError(f"asset {asset_key!r} not registered")

    if _graph is None:
        try:
            graph = build_graph(all_assets())
        except (AssetCycleError, UnresolvedDepError) as exc:
            session.rollback()
            raise RuntimeError(f"asset graph build failed before dispatch: {exc}") from exc
    else:
        graph = _graph

    target_defn = graph.defs[asset_key]
    target_partition_spec = (
        target_defn.partitions
        if isinstance(target_defn.partitions, DynamicPartitionsSpec)
        else None
    )

    if partition_key is not None and target_partition_spec is not None:
        if not has_partition_key(session, target_partition_spec, partition_key):
            raise UnknownPartitionKeyError(
                f"partition_key not registered for dimension {target_partition_spec.name!r}"
            )

    upstream_keys = graph.upstream(asset_key) if include_upstream else frozenset()
    to_mat = frozenset({asset_key, *upstream_keys})
    order = tuple(k for k in graph.topological if k in to_mat)

    pkeys: dict[AssetKey, str] = {}
    if partition_key is not None:
        pkeys[asset_key] = partition_key
        if target_partition_spec is not None:
            for up_key in upstream_keys:
                up_defn = graph.defs.get(up_key)
                if up_defn is None:
                    continue
                if up_defn.partitions == target_partition_spec:
                    pkeys[up_key] = partition_key

    plan = PolicyPlan(
        to_materialize=to_mat,
        decisions=tuple(
            PolicyDecision(
                key=k,
                reasons=frozenset({StaleReason.NEVER_MATERIALIZED}),
            )
            for k in order
        ),
        order=order,
    )

    metadata_by_asset = {asset_key: dict(metadata or {})} if metadata else None
    return run_plan(
        session,
        graph,
        plan,
        now=now,
        partition_keys=pkeys,
        metadata_by_asset=metadata_by_asset,
        deadline=deadline,
    )
