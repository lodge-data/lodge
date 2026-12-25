"""SLO dashboards across Lodge surfaces.

The existing ``backend.modules.slo.service`` derives SLOs for
scheduled tasks. This module extends that pattern to the rest of Lodge's
operational surfaces — ingestion, jobs, realtime, API throughput
— so a single admin page tells operators "is everything within
its objective right now?"

Each surface returns a :class:`SurfaceSlo` with:

- ``surface`` — short identifier the dashboard renders as a tile
- ``objective`` — the human-readable SLO target (e.g. "≥ 99%
  ingestion success over 24h")
- ``measured`` — the current measured value (str so the tile can
  render percentages, counts, durations uniformly)
- ``status`` — ``ok`` / ``degraded`` / ``breached`` / ``unknown``
- ``window`` — over what window the measurement was computed
- ``available`` — false for surfaces whose instrumentation isn't
  shipped yet (api latency p99, search latency, kernel uptime).
  The dashboard renders these as "instrumentation pending" so
  operators see the gap explicitly rather than fabricated numbers.

Compute is pure-read against existing tables. No new metrics
plumbing here — the goal is to expose what Lodge already
knows. Surfaces that need new instrumentation (latency
histograms via Prometheus parsing, kernel run tracking) are
explicitly out of scope and reported with ``available=false``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import func
from sqlmodel import Session, select

from backend.models.communications.realtime_connections import RealtimeConnection
from backend.models.documents.documents import Document
from backend.models.pipelines.pipeline_runs import PipelineRun
from backend.models.usage.events import UsageEvent

STATUS_OK = "ok"
STATUS_DEGRADED = "degraded"
STATUS_BREACHED = "breached"
STATUS_UNKNOWN = "unknown"

# Threshold map: success-rate floor below which we degrade /
# breach. The numbers are deliberate operator defaults — Lodge
# is self-hosted-per-org so operators can lower the bar locally
# if their workload tolerates it.
_INGESTION_OK_RATE = 0.99
_INGESTION_DEGRADED_RATE = 0.95
_JOBS_OK_RATE = 0.99
_JOBS_DEGRADED_RATE = 0.95


@dataclass(frozen=True)
class SurfaceSlo:
    surface: str
    title: str
    objective: str
    measured: str
    status: str
    window: str
    available: bool = True
    detail: Optional[str] = None


def _classify_success_rate(rate: float, *, ok_floor: float, degraded_floor: float) -> str:
    """Classify a 0..1 success rate against two floors. Anything
    below ``degraded_floor`` is breached, above ``ok_floor`` is ok,
    in between is degraded."""
    if rate >= ok_floor:
        return STATUS_OK
    if rate >= degraded_floor:
        return STATUS_DEGRADED
    return STATUS_BREACHED


def _ingestion_slo(session: Session, *, now: datetime) -> SurfaceSlo:
    """Ingestion success rate across the last 24h of documents
    that have reached a terminal status. ``pending`` rows aren't
    counted — they're in flight, not a failure."""
    since = now - timedelta(hours=24)
    rows = session.execute(
        select(Document.processing_status, func.count())
        .where(Document.created_at >= since)  # type: ignore[union-attr]
        .group_by(Document.processing_status)
    ).all()
    counts = {row[0]: row[1] for row in rows}
    success = counts.get("success", 0)
    failed = counts.get("failed", 0)
    skipped = counts.get("skipped_permanent", 0)
    terminal = success + failed + skipped
    if terminal == 0:
        return SurfaceSlo(
            surface="ingestion",
            title="Document ingestion",
            objective=f"≥ {int(_INGESTION_OK_RATE * 100)}% success over 24h",
            measured="no terminal documents",
            status=STATUS_UNKNOWN,
            window="24h",
            detail="No documents have reached a terminal state in the last 24h.",
        )
    rate = success / terminal
    return SurfaceSlo(
        surface="ingestion",
        title="Document ingestion",
        objective=f"≥ {int(_INGESTION_OK_RATE * 100)}% success over 24h",
        measured=f"{rate * 100:.1f}% ({success}/{terminal})",
        status=_classify_success_rate(
            rate,
            ok_floor=_INGESTION_OK_RATE,
            degraded_floor=_INGESTION_DEGRADED_RATE,
        ),
        window="24h",
        detail=(f"{success} success, {failed} failed, {skipped} skipped_permanent"),
    )


def _jobs_slo(session: Session, *, now: datetime) -> SurfaceSlo:
    """Pipeline-run success rate across the last 24h. ``running``
    is excluded; only terminal statuses contribute."""
    since = now - timedelta(hours=24)
    rows = session.execute(
        select(PipelineRun.status, func.count())
        .where(PipelineRun.created_at >= since)  # type: ignore[union-attr]
        .group_by(PipelineRun.status)
    ).all()
    counts = {row[0]: row[1] for row in rows}
    success = counts.get("success", 0)
    failed = counts.get("failed", 0)
    running = counts.get("running", 0)
    terminal = success + failed
    if terminal == 0:
        return SurfaceSlo(
            surface="jobs",
            title="Pipeline jobs",
            objective=f"≥ {int(_JOBS_OK_RATE * 100)}% success over 24h",
            measured=f"no terminal jobs ({running} running)",
            status=STATUS_UNKNOWN,
            window="24h",
            detail=(f"{running} running, no terminal jobs in the last 24h."),
        )
    rate = success / terminal
    return SurfaceSlo(
        surface="jobs",
        title="Pipeline jobs",
        objective=f"≥ {int(_JOBS_OK_RATE * 100)}% success over 24h",
        measured=f"{rate * 100:.1f}% ({success}/{terminal})",
        status=_classify_success_rate(
            rate,
            ok_floor=_JOBS_OK_RATE,
            degraded_floor=_JOBS_DEGRADED_RATE,
        ),
        window="24h",
        detail=f"{success} success, {failed} failed, {running} still running",
    )


def _realtime_slo(session: Session, *, now: datetime) -> SurfaceSlo:
    """Realtime connection activity over the last hour.

    There's no ``error_rate`` shape for realtime since
    disconnects are a normal user signal. Instead we surface a
    throughput indicator: count of distinct connections that
    opened in the last hour. Status is informational
    (``unknown`` only when the table is empty across the
    deployment, which is itself a meaningful signal — nobody is
    using the collaboration features).
    """
    since = now - timedelta(hours=1)
    count = session.execute(
        select(func.count())
        .select_from(RealtimeConnection)
        .where(RealtimeConnection.created_at >= since)  # type: ignore[union-attr]
    ).scalar_one()
    if count == 0:
        return SurfaceSlo(
            surface="realtime",
            title="Realtime collaboration",
            objective="any connections in last 1h",
            measured="0",
            status=STATUS_UNKNOWN,
            window="1h",
            detail=(
                "No realtime connections opened in the last hour. Either "
                "no one is collaborating right now, or the realtime service "
                "is offline."
            ),
        )
    return SurfaceSlo(
        surface="realtime",
        title="Realtime collaboration",
        objective="any connections in last 1h",
        measured=f"{count} connection(s)",
        status=STATUS_OK,
        window="1h",
    )


def _api_throughput_slo(session: Session, *, now: datetime) -> SurfaceSlo:
    """API request throughput over the last hour from the
    metering ``api_calls`` counter. Reports ``unknown`` when
    metering is not enabled — the table will be empty and the
    rate is unmeasurable, not zero."""
    since = now - timedelta(hours=1)
    count = session.execute(
        select(func.coalesce(func.sum(UsageEvent.quantity), 0))
        .where(UsageEvent.metric == "api_calls")
        .where(UsageEvent.emitted_at >= since)  # type: ignore[union-attr]
    ).scalar_one()
    if count == 0:
        return SurfaceSlo(
            surface="api",
            title="API throughput",
            objective="any requests in last 1h",
            measured="0",
            status=STATUS_UNKNOWN,
            window="1h",
            detail=(
                "No api_calls usage events in the last hour. Metering may "
                "be disabled (LODGE_METERING_ENABLED=false) or the "
                "deployment is genuinely idle."
            ),
        )
    return SurfaceSlo(
        surface="api",
        title="API throughput",
        objective="any requests in last 1h",
        measured=f"{count:,} request(s)",
        status=STATUS_OK,
        window="1h",
    )


def _api_latency_slo() -> SurfaceSlo:
    """API request-latency p99 — instrumentation pending.

    Lodge exposes a Prometheus ``/metrics`` endpoint with
    ``request_duration_seconds`` histograms. Surfacing a p99
    here would require either parsing Prometheus's text format
    (brittle) or shipping a histogram-aware aggregator (out of
    scope here). This surface is reported as ``available=false`` so
    the dashboard renders "instrumentation pending" rather than
    fabricating a number.
    """
    return SurfaceSlo(
        surface="api_latency",
        title="API latency p99",
        objective="< 500ms p99 over 1h",
        measured="instrumentation pending",
        status=STATUS_UNKNOWN,
        window="1h",
        available=False,
        detail=(
            "Lodge exposes /metrics histograms but the SLO computation "
            "for percentiles is not yet wired. Operators can wire their "
            "own dashboard against the Prometheus scrape."
        ),
    )


def _search_latency_slo() -> SurfaceSlo:
    return SurfaceSlo(
        surface="search",
        title="Search latency",
        objective="< 1s p99 over 1h",
        measured="instrumentation pending",
        status=STATUS_UNKNOWN,
        window="1h",
        available=False,
        detail=(
            "OpenSearch query latency is not currently sampled into a "
            "table; operators can read it directly from OpenSearch's "
            "``_cluster/stats`` endpoint."
        ),
    )


def compute_surface_dashboards(session: Session) -> list[SurfaceSlo]:
    """Run every surface's SLO check and return them in the
    order the dashboard renders. Surfaces are independent — one
    failing query doesn't block the others. A query that raises
    falls back to a ``status=unknown`` surface with the
    exception type in the detail."""
    now = datetime.now(timezone.utc)
    out: list[SurfaceSlo] = []
    for fn in (_ingestion_slo, _jobs_slo, _realtime_slo, _api_throughput_slo):
        try:
            out.append(fn(session, now=now))
        except Exception as exc:  # noqa: BLE001 — defensive
            name = fn.__name__.removeprefix("_").removesuffix("_slo")
            out.append(
                SurfaceSlo(
                    surface=name,
                    title=name.title(),
                    objective="—",
                    measured="error",
                    status=STATUS_UNKNOWN,
                    window="—",
                    detail=f"query failed: {type(exc).__name__}",
                )
            )
    out.append(_api_latency_slo())
    out.append(_search_latency_slo())
    return out


__all__ = [
    "STATUS_BREACHED",
    "STATUS_DEGRADED",
    "STATUS_OK",
    "STATUS_UNKNOWN",
    "SurfaceSlo",
    "compute_surface_dashboards",
]
