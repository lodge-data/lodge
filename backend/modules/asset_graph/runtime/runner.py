"""Asset-graph runtime — executes a :class:`PolicyPlan`.

The policy evaluator decides WHAT to materialize; this module
decides HOW: iterates ``plan.order``, invokes each asset's
``compute`` function with injected upstream results, isolates
per-asset failures, and skips downstream of any failure (a
downstream asset's input isn't fresh if its upstream raised).

Compute-function signature: ``compute(*, context)`` where
``context`` is a :class:`RunContext` carrying the active DB
session + the materialized results of every direct upstream. A
compute function that doesn't need either still has to accept
the kwarg — keeps the runtime contract uniform. Not passing
context positional-first matters: future runtime extensions
(partitions, retries, run-id) go through the same dict without
breaking every asset signature.

Scope: in-process execution. Parallel execution across assets
with no dep relationship is a follow-up — this runner executes
serially, in topological order, which is correct for any DAG
shape but can leave parallelism on the table for wide graphs.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import StrEnum
from types import MappingProxyType
from typing import Any, Mapping, Optional

from sqlmodel import Session

from backend.modules.asset_graph.core.graph import AssetGraph
from backend.modules.asset_graph.core.policies import PolicyPlan
from backend.modules.asset_graph.core.types import AssetKey
from backend.modules.asset_graph.runtime.deadline import (
    GraphExecutionCancelled,
    GraphExecutionDeadline,
)
from backend.modules.events.bus import deferred_dispatch

logger = logging.getLogger(__name__)


class RunStatus(StrEnum):
    SUCCESS = "success"
    FAILED = "failed"
    # The asset didn't run because one of its transitive upstreams
    # failed on this tick — running it would read stale input.
    SKIPPED_UPSTREAM_FAILED = "skipped_upstream_failed"
    CANCELLED = "cancelled"


@dataclass(frozen=True)
class RunContext:
    """Kwarg bag passed to every compute function.

    ``session`` is the request-scoped DB handle. The runner protects each
    compute with a SAVEPOINT; computes that deliberately publish durable
    phase checkpoints may still commit them. ``upstream`` maps a
    dep's key → the value its compute returned on this tick.
    Missing entries mean either (a) the dep wasn't in
    ``plan.order`` (not due this tick) or (b) the dep returned
    None. Compute functions should treat None / missing the same
    way — re-read from the DB, don't rely on the in-memory pipe.
    """

    session: Session
    # ``Mapping`` + ``MappingProxyType`` at construction make the
    # upstream dict read-only to compute functions. Without this,
    # a compute doing ``context.upstream["foo"] = patched`` would
    # silently mutate the runner's accumulator dict and corrupt
    # every subsequent asset's context on the same tick.
    upstream: Mapping[AssetKey, Any]
    # Materialization timestamp seed — callers who want to record
    # an asset_materialization row for their output use this so
    # every row in one run shares a timestamp (useful for
    # batch-reasoning: "everything emitted at T was part of run R").
    now: datetime
    # Partition key for the current compute invocation, or None
    # when the asset isn't partitioned. The partition-spec layer
    # ships the slot so compute signatures stay stable; backfill
    # actually populates it on per-partition dispatch.
    partition_key: Optional[str] = None
    # Caller-owned execution metadata for this compute invocation.
    # Sensor and pipeline dispatch use this to pass trigger provenance
    # without widening every asset function signature.
    metadata: Mapping[str, Any] = field(default_factory=dict)
    deadline: GraphExecutionDeadline | None = None


@dataclass(frozen=True)
class AssetRunResult:
    key: AssetKey
    status: RunStatus
    error: Optional[str] = None
    # Latency for observability / admin dashboard.
    duration_ms: int = 0


@dataclass(frozen=True)
class MaterializationRunResult:
    per_asset: tuple[AssetRunResult, ...]
    results: dict[AssetKey, Any] = field(default_factory=dict)

    @property
    def succeeded(self) -> int:
        return sum(1 for r in self.per_asset if r.status == RunStatus.SUCCESS)

    @property
    def failed(self) -> int:
        return sum(1 for r in self.per_asset if r.status == RunStatus.FAILED)

    @property
    def skipped(self) -> int:
        return sum(1 for r in self.per_asset if r.status == RunStatus.SKIPPED_UPSTREAM_FAILED)


def run_plan(
    session: Session,
    graph: AssetGraph,
    plan: PolicyPlan,
    *,
    now: Optional[datetime] = None,
    partition_keys: Optional[Mapping[AssetKey, str]] = None,
    metadata_by_asset: Optional[Mapping[AssetKey, Mapping[str, Any]]] = None,
    deadline: GraphExecutionDeadline | None = None,
) -> MaterializationRunResult:
    """Execute a policy plan, one asset at a time, in topological
    order.

    ``partition_keys`` maps
    per-partitioned-asset keys to the specific partition to
    materialize on this run. Unpartitioned assets ignore the map.
    Backfill has its own per-partition runner; this
    parameter lets a caller dispatch multiple distinct assets in
    one tick where each picks its own partition (the natural
    sensor-driven case).

    Failure semantics: each compute runs in its own database SAVEPOINT.
    Per-asset exceptions roll back its uncommitted writes and suppress its
    deferred domain-event dispatches, then are caught and recorded as
    ``FAILED`` — the batch continues with a usable session. An explicit
    compute-owned commit is a durable checkpoint and therefore survives a
    later failure; the SAVEPOINT still discards work after that checkpoint.
    Any asset whose
    transitive upstream set contains a failed asset is marked
    ``SKIPPED_UPSTREAM_FAILED`` and its compute is never invoked.
    This matches the Dagster run behavior ("failed run fans out
    to downstream skips") without persisting run metadata yet —
    that is added later.

    The scheduled-task wrapper owns the outer transaction and commits after
    recording the run summary. A compute may also own an explicit commit when
    it has a durable post-commit contract (for example, projection table
    maintenance); the runner releases its SAVEPOINT bookkeeping safely in
    that case and continues to record the per-asset result.
    """
    if now is None:
        now = datetime.now(timezone.utc)
    pkeys: Mapping[AssetKey, str] = partition_keys or {}
    metadata_map: Mapping[AssetKey, Mapping[str, Any]] = metadata_by_asset or {}

    results: dict[AssetKey, Any] = {}
    per_asset: list[AssetRunResult] = []
    failed_keys: set[AssetKey] = set()

    for key in plan.order:
        # Detect upstream failure — transitive set includes every
        # ancestor, so a grandparent failure correctly skips the
        # grandchild on the SAME tick rather than letting it run
        # with stale input.
        blocked_by = {up for up in graph.upstream(key) if up in failed_keys}
        if blocked_by:
            per_asset.append(
                AssetRunResult(
                    key=key,
                    status=RunStatus.SKIPPED_UPSTREAM_FAILED,
                    error=f"Upstream failed: {sorted(blocked_by)[0]}",
                )
            )
            # A skipped key is also treated as "failed" for
            # downstream propagation — its output isn't fresh.
            failed_keys.add(key)
            continue

        ctx = RunContext(
            session=session,
            upstream=MappingProxyType(
                {dep: results[dep] for dep in graph.deps_of[key] if dep in results}
            ),
            now=now,
            partition_key=pkeys.get(key),
            metadata=MappingProxyType(dict(metadata_map.get(key, {}))),
            deadline=deadline,
        )
        compute = graph.defs[key].compute

        # perf_counter is monotonic — immune to NTP steps / wall-
        # clock corrections that would produce negative or wildly
        # inflated duration_ms on a long-running scheduler.
        started = time.perf_counter()
        try:
            if deadline is not None:
                deadline.check()
            # The deferral window must wrap the SAVEPOINT: on success the
            # nested transaction is released before its events are dispatched;
            # on failure the SAVEPOINT rolls back before the deferral window
            # drops the corresponding notifications.  Reversing these contexts
            # can announce database work that subsequently fails to persist.
            with deferred_dispatch():
                # A compute may own an explicit commit as a durable phase
                # checkpoint.  A normal ``with session.begin_nested()`` then
                # tries to exit an already-closed transaction and poisons the
                # dispatch tick (notably the graph projection's post-commit
                # table maintenance).  Manage the SAVEPOINT explicitly so a
                # compute-owned commit remains a supported runtime contract.
                nested = session.begin_nested()
                try:
                    value = compute(context=ctx)
                except BaseException:
                    if nested.is_active:
                        nested.rollback()
                    else:
                        # An explicit compute commit closed the SAVEPOINT;
                        # writes after that checkpoint belong to the fresh
                        # transaction and must still be discarded on failure.
                        session.rollback()
                    raise
                else:
                    if nested.is_active:
                        nested.commit()
        except GraphExecutionCancelled as exc:
            duration = int((time.perf_counter() - started) * 1000)
            failed_keys.add(key)
            per_asset.append(
                AssetRunResult(
                    key=key,
                    status=RunStatus.CANCELLED,
                    error=str(exc),
                    duration_ms=duration,
                )
            )
            continue
        except Exception as exc:  # noqa: BLE001 — per-asset isolation
            logger.warning("Asset %s failed: %s", key, exc, exc_info=True)
            duration = int((time.perf_counter() - started) * 1000)
            failed_keys.add(key)
            per_asset.append(
                AssetRunResult(
                    key=key,
                    status=RunStatus.FAILED,
                    error=str(exc)[:500],
                    duration_ms=duration,
                )
            )
            continue

        duration = int((time.perf_counter() - started) * 1000)
        results[key] = value
        per_asset.append(
            AssetRunResult(
                key=key,
                status=RunStatus.SUCCESS,
                duration_ms=duration,
            )
        )

    return MaterializationRunResult(per_asset=tuple(per_asset), results=results)


__all__ = [
    "AssetRunResult",
    "MaterializationRunResult",
    "RunContext",
    "RunStatus",
    "run_plan",
]
