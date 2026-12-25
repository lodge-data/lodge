"""Admin cross-tenant billing reports.

Generates billing-grade aggregate reports of every (tenant, metric)
combination over a window. Distinct from the per-tenant usage
dashboard:

- the per-tenant dashboard = single tenant, live snapshot, includes quota status
- this report = all tenants, historical aggregate, CSV-friendly

Like the per-tenant usage dashboard, this aggregator is
also a thin read layer — one query per metric kind across the
window, grouped by tenant. At expected volumes (single-digit
tenants × six metrics × monthly cadence) the queries run in
milliseconds. Per-tenant materialized rollups are an escape
hatch for high-cardinality deployments.

For COUNTER metrics: ``SUM(quantity)`` over ``[since, until)``
grouped by ``tenant_id``.

For GAUGE metrics: the latest sample within the window per
tenant (DISTINCT ON tenant_id ORDER BY emitted_at DESC).
Snapshot-style: a tenant whose storage gauge was last sampled
mid-window appears at that value, not at zero.

Tenants present in ``tenants`` table but with no events in the
window do NOT emit a row. The CSV is for billing-relevant
aggregate, not exhaustive enumeration. The per-tenant usage
dashboard is the right tool when the operator needs every tenant ×
every-metric grid.
"""

from __future__ import annotations

import csv
import io
import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import Select, func, select
from sqlmodel import Session, col

from backend.models.tenants.tenants import Tenant
from backend.models.usage.events import USAGE_METRIC_NAMES, UsageEvent
from backend.modules.metering import METRIC_KIND, MetricKind

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class BillingReportRow:
    """One row of an aggregate billing report."""

    tenant_id: uuid.UUID
    tenant_name: str
    tenant_slug: str
    metric: str
    kind: str  # "counter" | "gauge"
    value: int
    period_start: datetime
    period_end: datetime


@dataclass(frozen=True)
class BillingReport:
    """Full aggregator output: rows + the resolved window. The
    window is carried on the result so callers don't have to
    re-derive it (and can't drift from the aggregator's view of
    "this month" / now)."""

    period_start: datetime
    period_end: datetime
    rows: list[BillingReportRow]


def _start_of_current_month(now: datetime) -> datetime:
    return datetime(now.year, now.month, 1, tzinfo=timezone.utc)


def _aware_utc(dt: Optional[datetime], default: datetime) -> datetime:
    """Coerce naive→UTC; return ``default`` when ``dt`` is None."""
    if dt is None:
        return default
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def generate_billing_report(
    session: Session,
    *,
    since: Optional[datetime] = None,
    until: Optional[datetime] = None,
    tenant_id: Optional[uuid.UUID] = None,
) -> BillingReport:
    """Aggregate every (tenant, metric) with usage in the window.

    Window defaults: ``since`` = start of current UTC month,
    ``until`` = now. The window is half-open ``[since, until)``
    matching the convention from
    :func:`backend.modules.metering.aggregate_usage`.

    Output rows are ordered ``(tenant_name, metric)`` so the CSV
    reads top-to-bottom in a billing-friendly grouping. Two
    tenants with the same name still order deterministically by
    UUID as a tiebreaker.

    Tenants with no events in the window are intentionally
    excluded — billing reports are about consumption, not
    enumeration. The per-tenant usage dashboard surfaces the
    "every tenant × every metric" grid for operational view.

    When ``tenant_id`` is supplied, the SUM/DISTINCT-ON
    queries filter to that tenant only — used by the per-tenant
    summary view to surface "this tenant's billing slice for the
    current window" alongside its quota status.
    """

    now = datetime.now(timezone.utc)
    period_start = _aware_utc(since, _start_of_current_month(now))
    period_end = _aware_utc(until, now)

    if period_end <= period_start:
        # Empty / inverted window — return empty, log so a
        # misconfigured caller sees the issue.
        logger.warning(
            "billing report window is empty or inverted: since=%s until=%s",
            period_start,
            period_end,
        )
        return BillingReport(
            period_start=period_start,
            period_end=period_end,
            rows=[],
        )

    # Counter metrics: aggregate SUM grouped by tenant_id.
    # Filter NULL tenant_id rows out — billing scope requires a
    # real tenant. The instance-default bucket isn't
    # billing-meaningful and would otherwise show as a "ghost
    # tenant" in the CSV.
    counter_metrics = [m for m in USAGE_METRIC_NAMES if METRIC_KIND[m] == MetricKind.COUNTER]
    counter_stmt = (
        select(
            col(UsageEvent.tenant_id),
            col(UsageEvent.metric),
            func.coalesce(func.sum(col(UsageEvent.quantity)), 0).label("value"),
        )
        .where(col(UsageEvent.metric).in_(counter_metrics))
        .where(col(UsageEvent.tenant_id).is_not(None))
        .where(col(UsageEvent.emitted_at) >= period_start)
        .where(col(UsageEvent.emitted_at) < period_end)
        .group_by(col(UsageEvent.tenant_id), col(UsageEvent.metric))
    )
    if tenant_id is not None:
        counter_stmt = counter_stmt.where(col(UsageEvent.tenant_id) == tenant_id)

    # Gauge metrics: DISTINCT ON (tenant, metric) latest sample
    # within window. Postgres DISTINCT ON pairs naturally with
    # ORDER BY tenant, metric, emitted_at DESC.
    gauge_metrics = [m for m in USAGE_METRIC_NAMES if METRIC_KIND[m] == MetricKind.GAUGE]
    # SQLAlchemy distinct(col, col) emits Postgres DISTINCT ON
    # when paired with the matching ORDER BY prefix.
    gauge_stmt: Select = (
        select(
            col(UsageEvent.tenant_id),
            col(UsageEvent.metric),
            col(UsageEvent.quantity).label("value"),
        )
        .where(col(UsageEvent.metric).in_(gauge_metrics))
        .where(col(UsageEvent.tenant_id).is_not(None))
        .where(col(UsageEvent.emitted_at) >= period_start)
        .where(col(UsageEvent.emitted_at) < period_end)
        .order_by(
            col(UsageEvent.tenant_id),
            col(UsageEvent.metric),
            col(UsageEvent.emitted_at).desc(),
        )
        .distinct(col(UsageEvent.tenant_id), col(UsageEvent.metric))
    )
    if tenant_id is not None:
        gauge_stmt = gauge_stmt.where(col(UsageEvent.tenant_id) == tenant_id)

    # Hydrate tenant names + slugs in one shot. The reports are
    # cross-tenant, so loading every tenant once + dict-lookup
    # is cheaper than per-row joins.
    tenants_by_id: dict[uuid.UUID, Tenant] = {
        t.id: t for t in session.scalars(select(Tenant)).all()
    }

    rows: list[BillingReportRow] = []
    for tenant_id, metric, value in session.execute(counter_stmt).all():
        tenant = tenants_by_id.get(tenant_id)
        if tenant is None:
            # Stale tenant_id (deleted but rows survived via
            # SET NULL — actually impossible since usage_events
            # has no FK on tenant_id, so this is the legitimate
            # case of a tenant deleted after recording usage).
            continue
        rows.append(
            BillingReportRow(
                tenant_id=tenant_id,
                tenant_name=tenant.name,
                tenant_slug=tenant.slug,
                metric=metric,
                kind=MetricKind.COUNTER.value,
                value=int(value),
                period_start=period_start,
                period_end=period_end,
            )
        )

    for tenant_id, metric, value in session.execute(gauge_stmt).all():
        tenant = tenants_by_id.get(tenant_id)
        if tenant is None:
            continue
        rows.append(
            BillingReportRow(
                tenant_id=tenant_id,
                tenant_name=tenant.name,
                tenant_slug=tenant.slug,
                metric=metric,
                kind=MetricKind.GAUGE.value,
                value=int(value),
                period_start=period_start,
                period_end=period_end,
            )
        )

    # Stable ordering: tenant_name, then metric, then UUID
    # tiebreaker. UUIDs aren't user-friendly but they're
    # deterministic for two tenants sharing a name.
    rows.sort(key=lambda r: (r.tenant_name, r.metric, str(r.tenant_id)))
    return BillingReport(
        period_start=period_start,
        period_end=period_end,
        rows=rows,
    )


# Excel / LibreOffice / Numbers / Google Sheets all interpret a
# cell beginning with one of these prefixes as a formula. A
# malicious or accidental tenant name like ``=HYPERLINK(...)`` or
# ``+1+1`` would trigger formula execution when an admin opens
# the CSV. Prepending a TAB neutralizes that without altering
# how the cell renders to a human reader.
_CSV_FORMULA_PREFIXES: tuple[str, ...] = ("=", "+", "-", "@", "\t", "\r")


def _csv_cell_safe(value: str) -> str:
    if value and value[0] in _CSV_FORMULA_PREFIXES:
        return "\t" + value
    return value


def report_to_csv(report: BillingReport) -> str:
    """Render the report as a CSV string with a header line.

    Column order pinned for stable parsing by downstream
    spreadsheets: tenant_id, tenant_name, tenant_slug, metric,
    kind, value, period_start, period_end. Timestamps emitted
    as ISO-8601 UTC.

    Empty reports still emit the header so a downstream pipeline
    parsing the file can distinguish "report ran, no usage" from
    "report failed". The window is preserved on the report
    dataclass even when ``rows`` is empty.
    """

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "tenant_id",
            "tenant_name",
            "tenant_slug",
            "metric",
            "kind",
            "value",
            "period_start",
            "period_end",
        ]
    )
    for r in report.rows:
        # Sanitize free-form text columns against CSV formula
        # injection. ``tenant_id`` / ``value`` / timestamps are
        # not user-controllable in shape so they bypass the
        # filter. ``metric`` and ``kind`` come from a closed
        # registry but get the same treatment as defence in
        # depth (zero cost, prevents future-PR regressions).
        writer.writerow(
            [
                str(r.tenant_id),
                _csv_cell_safe(r.tenant_name),
                _csv_cell_safe(r.tenant_slug),
                _csv_cell_safe(r.metric),
                _csv_cell_safe(r.kind),
                r.value,
                r.period_start.isoformat(),
                r.period_end.isoformat(),
            ]
        )
    return buf.getvalue()


__all__ = [
    "BillingReport",
    "BillingReportRow",
    "generate_billing_report",
    "report_to_csv",
]
