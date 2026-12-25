"""Per-project cost attribution within a tenant.

Reads against the ``usage_events`` stream and breaks down a
tenant's consumption by project. Operators consume this for
internal chargeback or to identify which projects are driving
the bulk of the bill.

Distinct from the sibling read paths:

- per-tenant dashboard = single tenant, every metric, no
  project breakdown
- cross-tenant billing = every tenant, every metric, no
  project breakdown
- this module = single tenant, every metric, broken down by
  project_id

Per-transform cost attribution within a project is already
shipped in ``backend/modules/transforms/metering.py
::summarize_project_usage``; this module doesn't duplicate it.

Counter metrics: ``SUM(quantity) GROUP BY (project_id, metric)``
over ``[since, until)``. Gauge metrics use a project-grouped
DISTINCT ON for "latest sample within window per project".

Rows where ``project_id IS NULL`` are excluded — events emitted
without a project (request-level api_calls without a
project-scoped path, system telemetry) don't fit the
per-project chargeback story. The per-tenant usage dashboard
remains the right place to see those.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import Select, func, select
from sqlmodel import Session, col

from backend.models.projects.projects import Project
from backend.models.usage.events import USAGE_METRIC_NAMES, UsageEvent
from backend.modules.metering import METRIC_KIND, MetricKind

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ProjectCostRow:
    """One (project, metric) row of a tenant's cost attribution."""

    project_id: uuid.UUID
    project_name: str
    metric: str
    kind: str  # "counter" | "gauge"
    value: int


@dataclass(frozen=True)
class ProjectCostAttribution:
    """Full aggregator output for one tenant: rows + resolved
    window. Same shape rationale as the cross-tenant
    ``BillingReport`` — the window is carried on the result so
    callers don't re-derive "this month" / now."""

    tenant_id: uuid.UUID
    period_start: datetime
    period_end: datetime
    rows: list[ProjectCostRow]


def _start_of_current_month(now: datetime) -> datetime:
    return datetime(now.year, now.month, 1, tzinfo=timezone.utc)


def _aware_utc(dt: Optional[datetime], default: datetime) -> datetime:
    """Coerce naive→UTC; return ``default`` when ``dt`` is None."""
    if dt is None:
        return default
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def generate_project_cost_attribution(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    since: Optional[datetime] = None,
    until: Optional[datetime] = None,
) -> ProjectCostAttribution:
    """Aggregate every (project, metric) within a tenant for the
    window. Row order is ``(project_name, metric)`` for stable
    rendering across reads; UUID tiebreaker handles two projects
    sharing a name.

    Defaults: ``since`` = start of current UTC month, ``until`` =
    now. Half-open ``[since, until)`` matches the billing-report
    and usage-event window convention.

    Projects without events in the window do not emit rows. NULL
    project_id rows excluded entirely (request-level api_calls
    that didn't carry a project context, system telemetry).
    """

    now = datetime.now(timezone.utc)
    period_start = _aware_utc(since, _start_of_current_month(now))
    period_end = _aware_utc(until, now)

    if period_end <= period_start:
        logger.warning(
            "cost-attribution window is empty or inverted: since=%s until=%s",
            period_start,
            period_end,
        )
        return ProjectCostAttribution(
            tenant_id=tenant_id,
            period_start=period_start,
            period_end=period_end,
            rows=[],
        )

    counter_metrics = [m for m in USAGE_METRIC_NAMES if METRIC_KIND[m] == MetricKind.COUNTER]
    counter_stmt = (
        select(
            col(UsageEvent.project_id),
            col(UsageEvent.metric),
            func.coalesce(func.sum(col(UsageEvent.quantity)), 0).label("value"),
        )
        .where(col(UsageEvent.tenant_id) == tenant_id)
        .where(col(UsageEvent.metric).in_(counter_metrics))
        .where(col(UsageEvent.project_id).is_not(None))
        .where(col(UsageEvent.emitted_at) >= period_start)
        .where(col(UsageEvent.emitted_at) < period_end)
        .group_by(col(UsageEvent.project_id), col(UsageEvent.metric))
    )

    gauge_metrics = [m for m in USAGE_METRIC_NAMES if METRIC_KIND[m] == MetricKind.GAUGE]
    gauge_stmt: Select = (
        select(
            col(UsageEvent.project_id),
            col(UsageEvent.metric),
            col(UsageEvent.quantity).label("value"),
        )
        .where(col(UsageEvent.tenant_id) == tenant_id)
        .where(col(UsageEvent.metric).in_(gauge_metrics))
        .where(col(UsageEvent.project_id).is_not(None))
        .where(col(UsageEvent.emitted_at) >= period_start)
        .where(col(UsageEvent.emitted_at) < period_end)
        .order_by(
            col(UsageEvent.project_id),
            col(UsageEvent.metric),
            col(UsageEvent.emitted_at).desc(),
        )
        .distinct(col(UsageEvent.project_id), col(UsageEvent.metric))
    )

    # Buffer both result sets first so we can hydrate ONLY the
    # project IDs actually appearing in the report, instead of
    # loading every Project row in the database. Two-pass shape:
    #   1. Collect (project_id, metric, value) tuples + the
    #      distinct project_ids
    #   2. Single ``Project.id IN (...)`` lookup
    # ``usage_events.project_id`` has ON DELETE SET NULL, so a
    # row with non-NULL project_id is guaranteed to have a
    # matching Project row — the IN-list query never misses.
    counter_results = session.execute(counter_stmt).all()
    gauge_results = session.execute(gauge_stmt).all()
    project_ids_in_report: set[uuid.UUID] = {row[0] for row in counter_results}
    project_ids_in_report.update(row[0] for row in gauge_results)
    projects_by_id: dict[uuid.UUID, Project] = (
        {
            p.id: p
            for p in session.scalars(
                select(Project).where(col(Project.id).in_(project_ids_in_report))
            ).all()
        }
        if project_ids_in_report
        else {}
    )

    rows: list[ProjectCostRow] = []
    for project_id, metric, value in counter_results:
        proj = projects_by_id[project_id]
        rows.append(
            ProjectCostRow(
                project_id=project_id,
                project_name=proj.name,
                metric=metric,
                kind=MetricKind.COUNTER.value,
                value=int(value),
            )
        )

    for project_id, metric, value in gauge_results:
        proj = projects_by_id[project_id]
        rows.append(
            ProjectCostRow(
                project_id=project_id,
                project_name=proj.name,
                metric=metric,
                kind=MetricKind.GAUGE.value,
                value=int(value),
            )
        )

    rows.sort(key=lambda r: (r.project_name, r.metric, str(r.project_id)))
    return ProjectCostAttribution(
        tenant_id=tenant_id,
        period_start=period_start,
        period_end=period_end,
        rows=rows,
    )


__all__ = [
    "ProjectCostAttribution",
    "ProjectCostRow",
    "generate_project_cost_attribution",
]
