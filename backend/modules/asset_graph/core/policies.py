"""Auto-materialization policy evaluator.

Given an :class:`AssetGraph`, the current time, and a map of
``last_materialized_at`` timestamps per asset key, decide which
assets should re-materialize on this tick.

Two independent triggers:

1. **Freshness SLA expired.** The asset declared
   ``freshness_sla=timedelta(hours=N)`` on the decorator; its
   last materialization was more than N ago (or absent). The
   asset is "stale" — schedule it.

2. **Upstream has fresher data.** An upstream asset materialized
   more recently than this one did. The asset's inputs changed;
   the downstream needs to re-run to stay consistent.

The evaluator returns the union of both sets, plus transitively-
required upstream keys. The scheduler then materializes
them in topological order. Decision logic is pure — takes a
timestamp map, returns a key set — so it's trivial to unit-test
without any scheduler or database infrastructure.

This module owns the policy evaluation function + types. The
actual scheduled-task wrapper (tick handler, lock, DB read of
materialization timestamps, dispatch of materializations) lives
in the scheduler layer.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import StrEnum
from typing import Optional

from backend.modules.asset_graph.core.graph import AssetGraph
from backend.modules.asset_graph.core.types import AssetKey

logger = logging.getLogger(__name__)


class StaleReason(StrEnum):
    """Why an asset was selected for materialization. Exposed on
    :class:`PolicyDecision` so admin dashboards + tests can
    distinguish a freshness-driven re-run from an upstream-change
    re-run without heuristics."""

    FRESHNESS_EXPIRED = "freshness_expired"
    UPSTREAM_FRESHER = "upstream_fresher"
    NEVER_MATERIALIZED = "never_materialized"


@dataclass(frozen=True)
class PolicyDecision:
    """Per-asset evaluation outcome. ``reasons`` carries every
    independent trigger that fired — an asset with both a stale
    SLA and a fresher upstream reports both so the admin can
    see the full picture."""

    key: AssetKey
    reasons: frozenset[StaleReason]


@dataclass(frozen=True)
class PolicyPlan:
    """Aggregate output of :func:`evaluate_policies`.

    ``to_materialize`` is the set of keys the scheduler should
    run this tick. ``decisions`` carries the detailed reasoning
    keyed by asset for observability — **ordered topologically**,
    same slice as ``order``, so callers that iterate either field
    see identical key sequences. ``order`` is the topological
    sub-ordering restricted to ``to_materialize`` — the scheduler
    iterates in-order so upstream writes land before the
    downstream reads them.
    """

    to_materialize: frozenset[AssetKey]
    decisions: tuple[PolicyDecision, ...]
    order: tuple[AssetKey, ...]


def evaluate_policies(
    graph: AssetGraph,
    *,
    now: datetime,
    last_materialized: dict[AssetKey, Optional[datetime]],
) -> PolicyPlan:
    """Decide which assets to materialize on this tick.

    ``last_materialized`` maps every asset key to its most-recent
    materialization timestamp, or ``None`` if the asset has never
    materialized. The caller (the scheduled task) builds this
    map by joining ``asset_materializations`` with the registered
    asset keys.

    Assets with no declared ``freshness_sla`` never trigger the
    SLA path — they're considered "materialized on demand" and
    only re-run when upstream changes. Making SLA strictly opt-in
    keeps the scheduler from thrashing on every asset.

    Upstream-fresher detection uses the transitive upstream walk:
    if ANY ancestor is fresher, the asset is scheduled. This
    matches Dagster's "materialized less recently than upstream"
    rule + aligns with the staleness badge logic.
    """
    decisions: list[PolicyDecision] = []
    to_materialize: set[AssetKey] = set()

    def _aware(dt: Optional[datetime]) -> Optional[datetime]:
        # DB columns typed DateTime(timezone=True) still return
        # naive datetimes from some driver paths (SQLite in tests,
        # specific psycopg2 configs). Treating naive as UTC
        # matches how every other timestamp in the codebase is
        # written (utcnow()) — same guard pattern as the email
        # digest cadence check. Without it, `now - ts`
        # raises TypeError at runtime when the scheduled task feeds
        # real DB reads into this evaluator.
        if dt is None:
            return None
        if dt.tzinfo is None:
            return dt.replace(tzinfo=timezone.utc)
        return dt

    for key in graph.topological:
        reasons: set[StaleReason] = set()
        defn = graph.defs[key]
        ts = _aware(last_materialized.get(key))

        # Never-materialized assets with an SLA are considered
        # due immediately. Never-materialized without an SLA stay
        # dormant — an on-demand asset isn't "stale" just because
        # nobody's asked for it yet.
        if ts is None:
            if defn.freshness_sla is not None:
                reasons.add(StaleReason.NEVER_MATERIALIZED)
        else:
            # SLA trigger — age exceeds the declared timedelta.
            if defn.freshness_sla is not None:
                age = now - ts
                if age >= defn.freshness_sla:
                    reasons.add(StaleReason.FRESHNESS_EXPIRED)

            # Upstream-fresher trigger — any ancestor has a newer
            # materialization. Walks the full transitive upstream
            # set via the graph's cached traversal. Ancestors
            # missing from ``last_materialized`` (or with ts=None)
            # are intentionally skipped — an upstream that has
            # never materialized cannot be "fresher than" this
            # asset. If that upstream is itself SLA-bound it gets
            # scheduled on its own via the NEVER_MATERIALIZED
            # path; when it next runs, this downstream becomes
            # stale via upstream-fresher on the subsequent tick.
            for upstream_key in graph.upstream(key):
                upstream_ts = _aware(last_materialized.get(upstream_key))
                if upstream_ts is not None and upstream_ts > ts:
                    reasons.add(StaleReason.UPSTREAM_FRESHER)
                    break

        if reasons:
            decisions.append(PolicyDecision(key=key, reasons=frozenset(reasons)))
            to_materialize.add(key)

    order = tuple(k for k in graph.topological if k in to_materialize)
    return PolicyPlan(
        to_materialize=frozenset(to_materialize),
        decisions=tuple(decisions),
        order=order,
    )


__all__ = [
    "PolicyDecision",
    "PolicyPlan",
    "StaleReason",
    "evaluate_policies",
]
