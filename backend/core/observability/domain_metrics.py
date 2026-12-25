"""Domain-level Prometheus metrics.

The HTTP request instrumentation is handled by ``configure_metrics``'s
``prometheus_fastapi_instrumentator`` — request count, latency
histogram, exception counter land automatically for every route.

This module adds the *domain* half of the "app + domain
metrics" scope: signals that matter for research-institutional
operators but aren't visible at the HTTP boundary.

Metrics:

- ``lodge_domain_events_dispatched_total{verb}`` — counter keyed
  on event verb (``asset.created``, ``project.member.added``, …).
  Counts events dispatched to in-process handlers. For
  ``publish_and_persist`` the increment happens after ``flush`` but
  before the caller's outer commit, so a rolled-back outer
  transaction will leave a counter tick behind that didn't land in
  ``domain_events`` — handlers already ran side-effects, so
  "dispatched" is the accurate word. Use the DB row count for a
  persistence-exact number.

- ``lodge_scheduled_task_runs_total{task_name, outcome}`` —
  counter split on ``success`` vs ``failure``. A failing periodic
  task doesn't propagate (see ``scheduled_tasks.run_task``), so
  without an explicit metric the only surface is log archaeology.

- ``lodge_scheduled_task_duration_seconds{task_name}`` —
  histogram of wall-clock duration. Buckets span milliseconds to
  minutes because the tasks span both (notification dispatch: ~50ms,
  OpenSearch reindex batch: ~60s).

Metric objects are created at import time — prometheus_client's
default registry is a module-level singleton, and re-registering the
same name raises ``ValueError: Duplicated timeseries...`` Creating
them eagerly means a hot-reload (uvicorn ``--reload``) picks up the
same objects rather than trying to register twice.

The observation helpers (:func:`observe_domain_event`,
:func:`observe_scheduled_task`) are cheap and always-on — callers
don't need to branch on ``settings.metrics_enabled``. When
scrape is disabled, the counters simply sit in memory unconsumed.

Handler failures must never take down the caller. Every hook is
wrapped in try/except + WARNING log; metrics are observability,
not a hard dependency.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Optional

from prometheus_client import Counter, Histogram

if TYPE_CHECKING:
    from backend.core.connectors.runtime import SyncResult

logger = logging.getLogger(__name__)


_DOMAIN_EVENTS_DISPATCHED = Counter(
    "lodge_domain_events_dispatched_total",
    "Count of domain events dispatched through the event bus.",
    labelnames=("verb",),
)

_SCHEDULED_TASK_RUNS = Counter(
    "lodge_scheduled_task_runs_total",
    "Scheduled task invocations split by success/failure.",
    labelnames=("task_name", "outcome"),
)

# Buckets span 10ms → 120s. Notification dispatch sits near 50ms,
# OpenSearch batch indexer runs hit 30-60s under load, so the tail
# needs to catch both without every handler landing in the overflow
# bucket.
_SCHEDULED_TASK_DURATION = Histogram(
    "lodge_scheduled_task_duration_seconds",
    "Wall-clock duration of scheduled task runs.",
    labelnames=("task_name",),
    buckets=(0.01, 0.05, 0.1, 0.5, 1.0, 5.0, 10.0, 30.0, 60.0, 120.0),
)

_CONNECTOR_SYNC_RUNS = Counter(
    "lodge_connector_sync_runs_total",
    "Connector sync runs split by connector type and final outcome.",
    labelnames=("connector_type", "outcome"),
)

_CONNECTOR_SYNC_DURATION = Histogram(
    "lodge_connector_sync_duration_seconds",
    "Wall-clock duration of connector sync runs.",
    labelnames=("connector_type", "outcome"),
    buckets=(0.5, 1.0, 2.5, 5.0, 10.0, 30.0, 60.0, 120.0, 300.0, 900.0, 1800.0),
)

_CONNECTOR_SYNC_FILES = Counter(
    "lodge_connector_sync_files_total",
    "Connector sync file counts by connector type, category, and outcome.",
    labelnames=("connector_type", "category", "outcome"),
)

_CONNECTOR_SYNC_SKIPPED_BYTES = Counter(
    "lodge_connector_sync_skipped_bytes_total",
    "Bytes skipped during connector sync by connector type, category, and bounded reason.",
    labelnames=("connector_type", "category", "reason"),
)

_CONNECTOR_SYNC_ERRORS = Counter(
    "lodge_connector_sync_errors_total",
    "Top-level connector sync errors split by connector type, error kind, and terminal state.",
    labelnames=("connector_type", "error_kind", "terminal"),
)


def observe_domain_event(verb: str) -> None:
    """Increment the published-events counter for ``verb``.

    Never raises. A prometheus_client internal error (extremely
    unlikely, but the default registry has global state) is logged
    at WARNING so the caller's primary work continues.
    """
    try:
        _DOMAIN_EVENTS_DISPATCHED.labels(verb=verb).inc()
    except Exception:  # pragma: no cover - defensive guard
        logger.warning("failed to record domain_events_dispatched metric", exc_info=True)


def observe_scheduled_task(
    task_name: str,
    *,
    outcome: str,
    duration_seconds: Optional[float],
) -> None:
    """Record a scheduled-task completion.

    ``outcome`` should be one of ``success`` / ``failure``. Other
    values are accepted (for future ``skipped`` / ``locked``
    differentiation) but will land as their own label cardinality
    bucket — keep the set small to avoid label explosion.

    ``duration_seconds`` may be ``None`` when the caller couldn't
    measure (e.g. lock-acquisition failure before the handler ran).
    In that case the histogram is skipped but the counter still
    increments.
    """
    try:
        _SCHEDULED_TASK_RUNS.labels(task_name=task_name, outcome=outcome).inc()
        if duration_seconds is not None:
            _SCHEDULED_TASK_DURATION.labels(task_name=task_name).observe(duration_seconds)
    except Exception:  # pragma: no cover - defensive guard
        logger.warning("failed to record scheduled_task metric for %s", task_name, exc_info=True)


def observe_connector_sync(
    connector_type: str,
    *,
    outcome: str,
    duration_seconds: float,
    result: "SyncResult",
) -> None:
    """Record aggregate metrics for a completed connector sync.

    Labels are deliberately bounded: connector type, fixed file
    categories, status outcomes, and a small skip-reason vocabulary
    emitted by ``StreamReader``. Connector/project/tenant IDs stay out
    of Prometheus labels to avoid high-cardinality series.
    """
    try:
        _CONNECTOR_SYNC_RUNS.labels(connector_type=connector_type, outcome=outcome).inc()
        _CONNECTOR_SYNC_DURATION.labels(
            connector_type=connector_type,
            outcome=outcome,
        ).observe(duration_seconds)
        for category, counts in result.per_category.items():
            for file_outcome in ("processed", "skipped", "failed"):
                count = counts.get(file_outcome, 0)
                if count:
                    _CONNECTOR_SYNC_FILES.labels(
                        connector_type=connector_type,
                        category=category,
                        outcome=file_outcome,
                    ).inc(count)
        for category, reasons in result.skipped_bytes_by_category_reason.items():
            for reason, byte_count in reasons.items():
                if byte_count:
                    _CONNECTOR_SYNC_SKIPPED_BYTES.labels(
                        connector_type=connector_type,
                        category=category,
                        reason=reason,
                    ).inc(byte_count)
    except Exception:  # pragma: no cover - defensive guard
        logger.warning("failed to record connector sync metrics", exc_info=True)


def observe_connector_sync_error(
    connector_type: str,
    *,
    error_kind: str,
    terminal: bool,
    duration_seconds: Optional[float] = None,
) -> None:
    """Record a top-level connector sync failure classification."""
    try:
        if duration_seconds is not None:
            _CONNECTOR_SYNC_RUNS.labels(connector_type=connector_type, outcome="error").inc()
            _CONNECTOR_SYNC_DURATION.labels(
                connector_type=connector_type,
                outcome="error",
            ).observe(duration_seconds)
        _CONNECTOR_SYNC_ERRORS.labels(
            connector_type=connector_type,
            error_kind=error_kind,
            terminal=str(terminal).lower(),
        ).inc()
    except Exception:  # pragma: no cover - defensive guard
        logger.warning("failed to record connector sync error metric", exc_info=True)
