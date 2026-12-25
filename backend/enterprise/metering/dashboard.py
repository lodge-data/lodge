"""Per-tenant usage dashboard aggregator.

Reads against the ``usage_events`` stream + the ``tenant_quotas``
table to produce a snapshot of every canonical metric for a
single tenant: current value, kind classification, and quota
status when configured.

The aggregator is a thin read-only function — no caching, no
materialized rollup. At expected volumes (hundreds of events
per metric per period for a typical tenant) the seven
``aggregate_usage`` / ``latest_usage`` queries combine into
sub-second response time. If a deployment ever generates
millions of events / period, a materialized view can be added
later; the call shape stays stable.

Distinct from the cross-tenant billing reports (cross-tenant CSV
export of aggregate usage for billing reconciliation): this
aggregator is per-tenant + UI-shaped + live; the billing reports
are bulk + offline + historical.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional

from sqlmodel import Session

from backend.enterprise.metering.quotas import (
    QUOTA_PERIOD_MONTHLY,
    QuotaStatus,
    check_quota_status,
)
from backend.modules.metering import (
    CANONICAL_METRICS,
    METRIC_KIND,
    MetricKind,
    aggregate_usage,
    latest_usage,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class MetricSnapshot:
    """Live status of one metric for one tenant.

    ``value`` is the metric-kind-correct read: SUM(quantity) for
    counters, latest sample for gauges. ``period`` is the window
    over which the value was computed — ignored for gauges (the
    latest sample is period-independent), but recorded so
    dashboards can label the column consistently.

    ``quota`` is None when no operator-configured cap exists for
    the (tenant, metric, period) tuple. When present it carries
    the structured status from the quota service's ``QuotaStatus``.
    """

    metric: str
    kind: str  # "counter" or "gauge" — flat string for JSON-friendly serialization
    period: str
    value: int
    quota: Optional[QuotaStatus]


@dataclass(frozen=True)
class TenantUsageSnapshot:
    """Full per-tenant dashboard payload — one MetricSnapshot per
    canonical metric, ordered to match
    :data:`backend.models.usage.events.USAGE_METRIC_NAMES` so the
    UI can render rows in a stable order across reads."""

    tenant_id: uuid.UUID
    period: str
    sampled_at: datetime
    metrics: list[MetricSnapshot]


def get_tenant_usage_snapshot(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    period: str = QUOTA_PERIOD_MONTHLY,
    now: Optional[datetime] = None,
) -> TenantUsageSnapshot:
    """Compute a full snapshot of every canonical metric for a
    tenant. Iterates :data:`CANONICAL_METRICS` so the result is
    deterministic + complete — every metric appears in the
    response, with ``value=0`` and ``quota=None`` when neither
    a usage row nor a quota exists for the scope.

    The ``period`` parameter scopes counter aggregation; gauges
    ignore it (latest sample wins).
    """

    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)

    # Defer the period-cutoff math to the quota module so the two
    # layers can never diverge on what "this month" means.
    from backend.enterprise.metering.quotas import _period_cutoff

    counter_cutoff = _period_cutoff(period, current)

    # Iterate USAGE_METRIC_NAMES (the model-side canonical tuple)
    # for stable ordering; CANONICAL_METRICS is a frozenset and
    # iteration order is undefined.
    from backend.models.usage.events import USAGE_METRIC_NAMES

    snapshots: list[MetricSnapshot] = []
    for metric in USAGE_METRIC_NAMES:
        kind = METRIC_KIND[metric]
        if kind == MetricKind.COUNTER:
            value = aggregate_usage(
                session,
                tenant_id=tenant_id,
                metric=metric,
                since=counter_cutoff,
            )
        else:
            latest = latest_usage(
                session,
                tenant_id=tenant_id,
                metric=metric,
            )
            value = latest if latest is not None else 0

        quota_status = check_quota_status(
            session,
            tenant_id=tenant_id,
            metric=metric,
            period=period,
            now=current,
        )

        snapshots.append(
            MetricSnapshot(
                metric=metric,
                kind=kind.value,
                period=period,
                value=value,
                quota=quota_status,
            )
        )

    # Defensive: pin that we returned a row for every canonical
    # metric. A future change that drops a metric from the
    # iteration tuple would silently shrink the dashboard
    # response. ``raise`` not ``assert`` — Python's -O flag
    # strips assertions, which would let the drift land in prod
    # silently.
    if len(snapshots) != len(CANONICAL_METRICS):
        raise RuntimeError(
            f"dashboard returned {len(snapshots)} metrics, expected "
            f"{len(CANONICAL_METRICS)} — "
            "USAGE_METRIC_NAMES drifted from CANONICAL_METRICS"
        )

    return TenantUsageSnapshot(
        tenant_id=tenant_id,
        period=period,
        sampled_at=current,
        metrics=snapshots,
    )


__all__ = [
    "MetricSnapshot",
    "TenantUsageSnapshot",
    "get_tenant_usage_snapshot",
]
