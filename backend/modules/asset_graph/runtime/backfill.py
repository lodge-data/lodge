"""Backfill tooling — re-materialize a partitioned asset across a
window of partition keys, optionally cascading to its downstream.

Called by the admin "backfill" action and by ad-hoc
scripts during initial load. Differs from the scheduler:

- Scheduler picks the current partition only. Backfill walks
  every partition in ``[since, until)``.
- Scheduler runs one compute per tick. Backfill runs one compute
  per partition key — potentially thousands — in a single call.
- Scheduler is event-driven (freshness SLA, upstream change).
  Backfill is user-driven (explicit window).

Per-partition failures are isolated — one bad partition doesn't
abort the whole window. ``cascade=True`` extends the backfill to
every downstream partitioned asset, re-using the same window so
a re-materialized upstream matches its dependents.

Scope: the pure backfill function. The scheduled-task wrapper,
audit events, and admin endpoint are left for the admin backfill UI
(frontend-first: the endpoint + UI ship together so the full
surface is E2E-verifiable in one change).
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from types import MappingProxyType
from typing import Optional

from sqlmodel import Session

from backend.modules.asset_graph.core.graph import AssetGraph
from backend.modules.asset_graph.core.types import AssetKey
from backend.modules.asset_graph.runtime.runner import RunContext, RunStatus

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class PartitionRunResult:
    """One partition's outcome. ``error`` is populated on FAILED."""

    key: AssetKey
    partition_key: str
    status: RunStatus
    duration_ms: int
    error: Optional[str] = None


@dataclass(frozen=True)
class BackfillResult:
    """Aggregate of one backfill invocation.

    ``per_partition`` is ordered the same way materialization
    happened: **topological position ASC, then partition key
    chronological ASC**. In other words every partition of an
    upstream asset appears before any partition of its
    downstream asset. Callers displaying progress UIs iterate
    the tuple directly; there's no need to re-sort.
    """

    per_partition: tuple[PartitionRunResult, ...]
    cascade: bool

    @property
    def total(self) -> int:
        return len(self.per_partition)

    @property
    def succeeded(self) -> int:
        return sum(1 for r in self.per_partition if r.status == RunStatus.SUCCESS)

    @property
    def failed(self) -> int:
        return sum(1 for r in self.per_partition if r.status == RunStatus.FAILED)


def backfill_asset(
    session: Session,
    graph: AssetGraph,
    key: AssetKey,
    *,
    since: datetime,
    until: datetime,
    cascade: bool = False,
    now: Optional[datetime] = None,
) -> BackfillResult:
    """Re-materialize every partition of ``key`` in
    ``[since, until)``. Raises ``ValueError`` if the target asset
    isn't partitioned (scheduler path handles unpartitioned
    re-runs; this entry point is partition-only to keep the
    contract uniform).

    Iteration order: per-asset, then by partition key ASC. When
    ``cascade=True`` the primary asset finishes all its
    partitions first, then each downstream partitioned asset runs
    the same window in topological order — upstream partitions
    land before downstream reads them.

    Failure semantics: per-partition exceptions are recorded as
    FAILED and the batch continues. Downstream cascade partitions
    for the SAME partition key are NOT skipped on a per-partition
    failure — backfill assumes the operator wants to see the full
    picture and will re-run targeted failures manually. This
    differs from the tick-scheduler which DOES skip
    downstream of a failure, because there the tick is cheap and
    atomic; a backfill tick is typically expensive and the
    operator's job involves reading the full report.
    """
    if now is None:
        now = datetime.now(timezone.utc)

    root = graph.defs.get(key)
    if root is None:
        raise ValueError(f"Asset {key!r} not in graph")
    if root.partitions is None:
        raise ValueError(
            f"Asset {key!r} is not partitioned — backfill requires a "
            "PartitionSpec on the decorator."
        )

    # Enumerate downstream partitioned assets (cascade=True only).
    # Topological order means ancestors materialize before their
    # dependents, same invariant the tick runner relies on.
    #
    # **Cascade terminates at unpartitioned boundaries.** If the
    # dep chain is ``raw (partitioned) → summary (unpartitioned)
    # → report (partitioned)``, ``report`` is NOT included in
    # the cascade: its direct upstream ``summary`` would not
    # re-materialize (backfill is partition-only), so running
    # ``report`` would read a stale ``summary``. Operators who
    # want that shape re-materialized use the scheduler or
    # invoke backfill separately on ``report`` once they've
    # manually updated ``summary``. Without this pruning, the
    # cascade produces silently-inconsistent output.
    targets: list[AssetKey] = [key]
    if cascade:
        eligible: set[AssetKey] = {key}
        for dep_key in graph.downstream(key):
            defn = graph.defs[dep_key]
            if defn.partitions is None:
                continue
            # Every direct parent must either be the backfill root
            # or also partitioned-and-eligible. If any direct
            # parent is unpartitioned (or the transitive walk
            # already pruned it), skip this node — its upstream
            # chain is broken for the cascade's purposes.
            parents = graph.deps_of[dep_key]
            if all(p in eligible for p in parents):
                targets.append(dep_key)
                eligible.add(dep_key)

    per_partition: list[PartitionRunResult] = []
    for target in targets:
        defn = graph.defs[target]
        spec = defn.partitions
        if spec is None:
            # Defensive — should have been filtered in the cascade
            # walk, but guard against unpartitioned cascade
            # neighbours slipping through.
            continue
        for partition_key in spec.keys_in(since, until):
            result = _run_one_partition(
                session,
                graph,
                target,
                partition_key=partition_key,
                now=now,
            )
            per_partition.append(result)

    return BackfillResult(
        per_partition=tuple(per_partition),
        cascade=cascade,
    )


def _run_one_partition(
    session: Session,
    graph: AssetGraph,
    key: AssetKey,
    *,
    partition_key: str,
    now: datetime,
) -> PartitionRunResult:
    """Invoke one compute for (key, partition_key). Same contract
    as the scheduler's per-asset invocation: exceptions caught, latency
    measured via perf_counter."""
    defn = graph.defs[key]
    # Backfill doesn't propagate in-memory upstream values across
    # partitions — each compute must re-read from the DB using
    # the partition_key + session in its context. Injecting stale
    # upstream state would be worse than no state (the compute
    # might skip its own DB read and return inconsistent data).
    ctx = RunContext(
        session=session,
        upstream=MappingProxyType({}),
        now=now,
        partition_key=partition_key,
    )
    started = time.perf_counter()
    try:
        defn.compute(context=ctx)
    except Exception as exc:  # noqa: BLE001 — per-partition isolation
        logger.warning(
            "Backfill partition %s/%s failed: %s",
            key,
            partition_key,
            exc,
            exc_info=True,
        )
        return PartitionRunResult(
            key=key,
            partition_key=partition_key,
            status=RunStatus.FAILED,
            duration_ms=int((time.perf_counter() - started) * 1000),
            error=str(exc)[:500],
        )
    return PartitionRunResult(
        key=key,
        partition_key=partition_key,
        status=RunStatus.SUCCESS,
        duration_ms=int((time.perf_counter() - started) * 1000),
    )


__all__ = ["BackfillResult", "PartitionRunResult", "backfill_asset"]
