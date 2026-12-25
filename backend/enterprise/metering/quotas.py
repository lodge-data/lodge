"""Per-tenant quota enforcement.

Reads against the ``usage_events`` stream to compute current
usage; compares against operator-configured caps in the
``tenant_quotas`` table.

Two read shapes the service exposes:

- :func:`check_quota_status` — returns a ``QuotaStatus`` dataclass
  (used, limit, exceeded, remaining) for dashboards + UIs that
  want to render a progress bar without enforcement.
- :func:`assert_quota` — same query, but raises
  ``QuotaExceededError`` when over. Call sites that need to
  block expensive work (transform dispatch, LLM calls) wire
  this in their pre-execution path.

Period boundaries (UTC):
- ``monthly``: 1st of current month, 00:00 UTC
- ``daily``: today, 00:00 UTC
- ``hourly``: current hour, :00 UTC
- ``total``: never resets — uses Unix epoch as cutoff so
  ``aggregate_usage`` returns the full sum

For COUNTER metrics (api_calls, compute_ms, llm_tokens_*) the
"used" value is SUM(quantity). For GAUGE metrics (storage_bytes,
active_users) the "used" value is the LATEST sample. The choice
follows the ``METRIC_KIND`` registry — the registry, not the
caller, decides which read shape applies.

Disabled quotas (``enabled=false``) report ``exceeded=False``
and skip the usage query entirely so an operator can pause
enforcement without dropping a row's configured limit.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional

from sqlmodel import Session, col, select

from backend.models.tenants.quotas import (
    QUOTA_PERIOD_MONTHLY,
    QUOTA_PERIODS,
    TenantQuota,
)
from backend.modules.metering import (
    CANONICAL_METRICS,
    METRIC_KIND,
    MetricKind,
    UnknownMetricError,
    aggregate_usage,
    latest_usage,
)
from backend.modules.metering.periods import (
    UnknownPeriodError as UnknownPeriodError,
)
from backend.modules.metering.periods import (
    period_cutoff as _period_cutoff,
)

logger = logging.getLogger(__name__)


class QuotaExceededError(RuntimeError):
    """Raised by :func:`assert_quota` when current usage is at or
    above the configured limit. Carries the structured status so
    callers can render a precise error response (e.g. "423/500
    api_calls used this month")."""

    def __init__(self, status: "QuotaStatus") -> None:
        self.status = status
        super().__init__(
            f"quota exceeded for tenant {status.tenant_id} metric "
            f"{status.metric} period {status.period}: "
            f"{status.used}/{status.limit}"
        )


@dataclass(frozen=True)
class QuotaStatus:
    """Snapshot of a (tenant, metric, period) quota's current state.

    ``used`` is non-negative; ``remaining`` is clamped at 0 so
    UIs can render a progress bar without negative-clamp boilerplate.
    ``exceeded`` mirrors ``used >= limit`` — equality counts as
    exceeded so a freshly-tipped quota refuses on the boundary
    rather than leaking one extra request.
    """

    tenant_id: uuid.UUID
    metric: str
    period: str
    limit: int
    used: int
    exceeded: bool
    remaining: int


def _compute_used(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    metric: str,
    period: str,
    now: datetime,
) -> int:
    """Read current usage for the (tenant, metric) scope. Picks
    counter-aggregation vs gauge-latest based on ``METRIC_KIND``.

    Raises :class:`UnknownMetricError` for unrecognized metrics —
    the metering helpers re-raise so the quota layer doesn't
    invent fallbacks for typos.
    """

    kind = METRIC_KIND.get(metric)
    if kind is None:
        raise UnknownMetricError(f"unknown metric {metric!r} (no MetricKind classification)")
    if kind == MetricKind.COUNTER:
        cutoff = _period_cutoff(period, now)
        return aggregate_usage(
            session,
            tenant_id=tenant_id,
            metric=metric,
            since=cutoff,
        )
    # GAUGE: latest sample wins. Period is irrelevant for gauges
    # — storage_bytes "today" is the same as storage_bytes "this
    # month": the most recent sample. The period column on the
    # quota row simply scopes the cap to a billing cycle for
    # admin clarity (e.g. "limit storage at 100GB this month").
    latest = latest_usage(
        session,
        tenant_id=tenant_id,
        metric=metric,
    )
    return latest if latest is not None else 0


def check_quota_status(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    metric: str,
    period: str = QUOTA_PERIOD_MONTHLY,
    now: Optional[datetime] = None,
) -> Optional[QuotaStatus]:
    """Return the quota status for the scope, or ``None`` when no
    quota is configured.

    Disabled quotas (``enabled=false``) return a status with
    ``exceeded=False`` AND ``used=0`` — the cap is preserved on
    the row but enforcement is paused. Distinguishes from "no
    quota configured" (returns ``None``) so dashboards can render
    "paused" badges.
    """

    if metric not in CANONICAL_METRICS:
        # Validate up front: a typoed metric must raise even when
        # no quota row exists for it. Returning None silently
        # would hide caller bugs.
        raise UnknownMetricError(
            f"unknown metric {metric!r}; must be one of {sorted(CANONICAL_METRICS)!r}"
        )
    if period not in QUOTA_PERIODS:
        raise UnknownPeriodError(
            f"unknown period {period!r}; must be one of {sorted(QUOTA_PERIODS)!r}"
        )

    quota = session.scalar(
        select(TenantQuota).where(
            col(TenantQuota.tenant_id) == tenant_id,
            col(TenantQuota.metric) == metric,
            col(TenantQuota.period) == period,
        )
    )
    if quota is None:
        return None
    return quota_status_for_row(session, quota, now=now)


def quota_status_for_row(
    session: Session,
    quota: TenantQuota,
    *,
    now: Optional[datetime] = None,
) -> QuotaStatus:
    """Status for a quota row the caller already loaded.

    :func:`check_quota_status` re-selects the row by (tenant, metric,
    period), which is the right shape when the caller knows only the
    scope. Callers that enumerate a tenant's configured quotas already
    hold the rows, and going back through the scope lookup would issue a
    second SELECT per row for data in hand — an N+1 on a path that runs
    every agent iteration. This is the same computation without it.
    """

    if not quota.enabled:
        # Cap preserved on the row, enforcement paused. Distinguished
        # from "no quota configured" by the caller, which gets None.
        return QuotaStatus(
            tenant_id=quota.tenant_id,
            metric=quota.metric,
            period=quota.period,
            limit=quota.limit_value,
            used=0,
            exceeded=False,
            remaining=quota.limit_value,
        )

    current = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    used = _compute_used(
        session,
        tenant_id=quota.tenant_id,
        metric=quota.metric,
        period=quota.period,
        now=current,
    )
    exceeded = used >= quota.limit_value
    remaining = max(0, quota.limit_value - used)
    return QuotaStatus(
        tenant_id=quota.tenant_id,
        metric=quota.metric,
        period=quota.period,
        limit=quota.limit_value,
        used=used,
        exceeded=exceeded,
        remaining=remaining,
    )


def assert_quota(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    metric: str,
    period: str = QUOTA_PERIOD_MONTHLY,
    now: Optional[datetime] = None,
) -> None:
    """Raise :class:`QuotaExceededError` if the (tenant, metric,
    period) is at or above its configured limit. No-op when:

    - no quota is configured for the scope
    - the configured quota is ``enabled=false``
    - usage is below the limit

    Equality counts as exceeded — a quota set to 500 refuses the
    501st event, not the 502nd. This matches user intent on a
    cap of "no more than 500" + leaves no off-by-one for billing
    reconciliation.
    """

    status = check_quota_status(
        session,
        tenant_id=tenant_id,
        metric=metric,
        period=period,
        now=now,
    )
    if status is None:
        return
    if status.exceeded:
        raise QuotaExceededError(status)


__all__ = [
    "QuotaExceededError",
    "QuotaStatus",
    "UnknownPeriodError",
    "assert_quota",
    "check_quota_status",
    "quota_status_for_row",
]
