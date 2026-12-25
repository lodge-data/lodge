"""Generic metering service.

Append-only writes + scoped aggregation reads against the
``usage_events`` table.

Two read shapes the helpers expose:

- :func:`aggregate_usage` — SUM(quantity) over [since, until)
  for **counter** metrics (compute_ms, llm_tokens_*, api_calls).
  Each row is a delta; the bill is the sum.

- :func:`latest_usage` — most recent ``quantity`` for **gauge**
  metrics (storage_bytes, active_users). Each row replaces the
  previous; the current value is the latest sample.

The :data:`METRIC_KIND` mapping documents which is which, so
callers don't have to know per-metric.

What's intentionally NOT here: the periodic worker that samples
gauges (the storage_bytes + active_users samplers land once they
have hooks into the relevant systems), the quota enforcement
gate, and the per-tenant rollup materialization (deferred until
raw-row scans become slow at scale; cheap at expected volumes).

Why metric is a CHECK constraint (not an enum): adding a metric
needs a migration. That friction is intentional — ad-hoc metric
names sprinkled across the codebase break aggregation queries
silently. The canonical set lives both in :data:`CANONICAL_METRICS`
and the migration's CHECK; tests pin the two against each other.
"""

from __future__ import annotations

import enum
import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import func, select
from sqlmodel import Session, col

from backend.models.base import utcnow
from backend.models.usage.events import USAGE_METRIC_NAMES, UsageEvent

# Canonical metric names — re-exported here so callers that already
# import from the metering module don't need a second import path.
# The model is the single source (its CHECK constraint references
# the same tuple); migration 0102 carries an identical literal.
METRIC_STORAGE_BYTES = "storage_bytes"
METRIC_DATABASE_BYTES = "database_bytes"
METRIC_COMPUTE_MS = "compute_ms"
METRIC_LLM_TOKENS_INPUT = "llm_tokens_input"
METRIC_LLM_TOKENS_OUTPUT = "llm_tokens_output"
METRIC_API_CALLS = "api_calls"
METRIC_ACTIVE_USERS = "active_users"
METRIC_EXTERNAL_PROVIDER_REQUESTS = "external_provider_requests"


class MetricKind(str, enum.Enum):
    """Determines which read helper applies to a metric.

    COUNTER rows are deltas; the value is SUM over a window.
    GAUGE rows are point-in-time samples; the value is the latest.
    """

    COUNTER = "counter"
    GAUGE = "gauge"


CANONICAL_METRICS: frozenset[str] = frozenset(USAGE_METRIC_NAMES)
# Pin: the per-metric constants must match the canonical tuple
# byte-for-byte. If a constant drifts, the value won't be in the
# frozenset and ``_validate_metric`` will reject it — so the
# assertion below catches typos at import time rather than at first
# write.
assert CANONICAL_METRICS == {
    METRIC_STORAGE_BYTES,
    METRIC_DATABASE_BYTES,
    METRIC_COMPUTE_MS,
    METRIC_LLM_TOKENS_INPUT,
    METRIC_LLM_TOKENS_OUTPUT,
    METRIC_API_CALLS,
    METRIC_ACTIVE_USERS,
    METRIC_EXTERNAL_PROVIDER_REQUESTS,
}, "metering metric constants drifted from USAGE_METRIC_NAMES"


METRIC_KIND: dict[str, MetricKind] = {
    METRIC_STORAGE_BYTES: MetricKind.GAUGE,
    METRIC_DATABASE_BYTES: MetricKind.GAUGE,
    METRIC_COMPUTE_MS: MetricKind.COUNTER,
    METRIC_LLM_TOKENS_INPUT: MetricKind.COUNTER,
    METRIC_LLM_TOKENS_OUTPUT: MetricKind.COUNTER,
    METRIC_API_CALLS: MetricKind.COUNTER,
    METRIC_ACTIVE_USERS: MetricKind.GAUGE,
    METRIC_EXTERNAL_PROVIDER_REQUESTS: MetricKind.COUNTER,
}


class UnknownMetricError(ValueError):
    """Raised when a caller passes a metric outside :data:`CANONICAL_METRICS`."""


def _validate_metric(metric: str) -> None:
    if metric not in CANONICAL_METRICS:
        raise UnknownMetricError(
            f"unknown metric {metric!r}; must be one of {sorted(CANONICAL_METRICS)!r}"
        )


def record_usage(
    session: Session,
    *,
    tenant_id: Optional[uuid.UUID],
    metric: str,
    quantity: int,
    project_id: Optional[uuid.UUID] = None,
    user_id: Optional[uuid.UUID] = None,
    details: Optional[dict[str, Any]] = None,
    emitted_at: Optional[datetime] = None,
) -> UsageEvent:
    """Insert one usage event into the caller's session.

    Negative ``quantity`` is intentionally permitted to support
    operator corrections (e.g. retracting a double-counted hook
    fire) — the SUM aggregation balances out at read time.

    Does NOT commit; the caller owns the transaction so metering
    rolls forward / back together with the surrounding work.
    """

    _validate_metric(metric)
    event = UsageEvent(
        tenant_id=tenant_id,
        project_id=project_id,
        user_id=user_id,
        metric=metric,
        quantity=quantity,
        emitted_at=emitted_at if emitted_at is not None else utcnow(),
        details=details,
    )
    session.add(event)
    session.flush()
    return event


def aggregate_usage(
    session: Session,
    *,
    tenant_id: Optional[uuid.UUID],
    metric: str,
    since: datetime,
    until: Optional[datetime] = None,
    project_id: Optional[uuid.UUID] = None,
    user_id: Optional[uuid.UUID] = None,
) -> int:
    """SUM(quantity) over ``[since, until)``.

    Use for COUNTER metrics where each row is a delta. The
    half-open window matches Postgres convention and avoids
    boundary-row double-counting when callers stitch consecutive
    windows.

    ``tenant_id=None`` matches NULL rows only (instance-default
    tenant scope). Cross-tenant aggregation is intentionally not
    a single helper call — billing reads must be tenant-scoped.

    Returns 0 when no rows match — never None — so callers can
    arithmetic the result without a defensive check.
    """

    _validate_metric(metric)
    stmt = select(func.coalesce(func.sum(col(UsageEvent.quantity)), 0)).where(
        col(UsageEvent.metric) == metric,
        col(UsageEvent.emitted_at) >= since,
    )
    if until is not None:
        stmt = stmt.where(col(UsageEvent.emitted_at) < until)
    if tenant_id is None:
        stmt = stmt.where(col(UsageEvent.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(UsageEvent.tenant_id) == tenant_id)
    if project_id is not None:
        stmt = stmt.where(col(UsageEvent.project_id) == project_id)
    if user_id is not None:
        stmt = stmt.where(col(UsageEvent.user_id) == user_id)
    return int(session.scalar(stmt) or 0)


def latest_usage(
    session: Session,
    *,
    tenant_id: Optional[uuid.UUID],
    metric: str,
    project_id: Optional[uuid.UUID] = None,
    user_id: Optional[uuid.UUID] = None,
) -> Optional[int]:
    """Most recent ``quantity`` for the scope, or None if no rows.

    Use for GAUGE metrics (storage_bytes, active_users) where
    each row replaces the prior sample.

    Tie-break is implementation-defined when two rows share an
    ``emitted_at``; in practice gauge samplers run on a schedule
    spaced wider than DB clock resolution, so collisions don't
    happen at expected volumes. If they ever did, the composite
    index ordering is still deterministic per Postgres for a
    fixed query plan.
    """

    _validate_metric(metric)
    stmt = (
        select(col(UsageEvent.quantity))
        .where(col(UsageEvent.metric) == metric)
        .order_by(col(UsageEvent.emitted_at).desc())
        .limit(1)
    )
    if tenant_id is None:
        stmt = stmt.where(col(UsageEvent.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(UsageEvent.tenant_id) == tenant_id)
    if project_id is not None:
        stmt = stmt.where(col(UsageEvent.project_id) == project_id)
    if user_id is not None:
        stmt = stmt.where(col(UsageEvent.user_id) == user_id)
    result = session.scalar(stmt)
    return int(result) if result is not None else None


__all__ = [
    "CANONICAL_METRICS",
    "METRIC_ACTIVE_USERS",
    "METRIC_API_CALLS",
    "METRIC_COMPUTE_MS",
    "METRIC_DATABASE_BYTES",
    "METRIC_EXTERNAL_PROVIDER_REQUESTS",
    "METRIC_KIND",
    "METRIC_LLM_TOKENS_INPUT",
    "METRIC_LLM_TOKENS_OUTPUT",
    "METRIC_STORAGE_BYTES",
    "MetricKind",
    "UnknownMetricError",
    "aggregate_usage",
    "latest_usage",
    "record_usage",
]
