"""API-call metering middleware.

Counts every billable HTTP request into the ``api_calls`` usage-events stream.
Tenant + project scope come from the TenantContextMiddleware +
ProjectContextMiddleware contextvars, which are still set when this
middleware records, because it is registered FIRST in ``main.py`` and so sits
innermost.

Usage is recorded in aggregate, the way request admission records its own
usage (``modules/metering/request_usage.py``). A request used to cost an insert
and a commit on the control pool (four round trips and a
worker thread); it now adds one to an in-memory bucket and touches no
database at all:

* each process counts requests per tenant, project, route template, method,
  status code and minute;
* every ``FLUSH_INTERVAL_S`` the buckets that changed are written in one
  statement, ONE ``usage_events`` row per process and bucket whose ``quantity``
  is the bucket's running total;
* the row id is derived from the process and the bucket, and the upsert writes
  the total rather than adding to it, so a flush retried after an ambiguous
  failure writes the same number again. Totals stay exact, and every reader of
  ``usage_events`` sums ``quantity`` (quotas, invoices, cost attribution, the
  SLO dashboard), so none of them changes.

A failed flush keeps its buckets for the next one; nothing is dropped. A process
that is killed loses at most the requests counted since its last flush (one
interval); a graceful shutdown flushes first. Metering never fails a request.

Path templating: ``details.route`` is ``request.scope["route"].path`` (the
FastAPI route pattern, e.g. ``/api/projects/{project_id}/workspace``), never the
resolved URL, so UUIDs stay out of JSONB; ``project_id`` is its own column. A
project id taken from a URL that names no project (a hostile or 404'd request)
is recorded at tenant scope: the write resolves it against ``projects`` and
stores NULL when no row matches, so one bad id cannot fail the whole flush.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from datetime import datetime

from sqlalchemy import text
from starlette.requests import Request
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from backend.config import settings
from backend.core.middleware.project_context import get_project_id
from backend.core.middleware.tenant_context import get_request_tenant_id, get_tenant_id
from backend.modules.metering.minute_totals import MinuteTotals, PeriodicFlush, Totals, minute

logger = logging.getLogger(__name__)


# Endpoints that aren't billable user-driven traffic. Health
# probes, Prometheus scrapes, and the public status page run
# many times a minute and would otherwise dominate the stream
# with noise. OpenAPI doc serving is similarly out-of-scope.
SKIP_PATH_PREFIXES: frozenset[str] = frozenset(
    {
        "/health",
        # K8s/Docker liveness + readiness probes hit
        # ``/healthz/live`` + ``/healthz/ready`` once every few
        # seconds across every replica — segment-aware skip
        # covers both without over-matching ``/healthcheck``.
        "/healthz",
        "/metrics",
        "/api/status",
        "/api/openapi.json",
        "/api/docs",
        "/api/redoc",
    }
)

# CORS preflight — by definition a no-semantic call.
SKIP_METHODS: frozenset[str] = frozenset({"OPTIONS"})

FLUSH_INTERVAL_S = 1.0

#: (tenant, project, route template, method, status code, minute)
Bucket = tuple[uuid.UUID | None, uuid.UUID | None, str, str, int, datetime]

# One row per process and bucket, carrying the bucket's running total: a retried
# flush rewrites the same totals. ``project`` resolves the URL's project id
# against the table, so an id that names no project lands as NULL.
_UPSERT = text(
    """
    INSERT INTO usage_events (id, tenant_id, project_id, metric, quantity, emitted_at, details)
    SELECT bucket.id, bucket.tenant_id, project.id, 'api_calls', bucket.quantity,
           bucket.emitted_at, bucket.details
      FROM jsonb_to_recordset(CAST(:buckets AS jsonb)) AS bucket(
             id uuid, tenant_id uuid, project_id uuid, quantity bigint,
             emitted_at timestamptz, details jsonb)
      LEFT JOIN projects project ON project.id = bucket.project_id
    ON CONFLICT (id) DO UPDATE
       SET quantity = EXCLUDED.quantity, details = EXCLUDED.details
    """
)


class ApiCallRecorder:
    """Per-process request counts, flushed in aggregate to ``usage_events``.

    The books are ``minute_totals.MinuteTotals`` (as request admission's): per
    bucket, the request count and the summed latency.
    """

    def __init__(self) -> None:
        self.process_id = uuid.uuid4()
        self._totals: MinuteTotals[Bucket] = MinuteTotals(width=2)
        self._flusher = PeriodicFlush(self.flush, lambda: FLUSH_INTERVAL_S)

    def add(
        self,
        *,
        tenant_id: uuid.UUID | None,
        project_id: uuid.UUID | None,
        route: str,
        method: str,
        status_code: int,
        elapsed_ms: int,
        now: datetime | None = None,
    ) -> None:
        bucket: Bucket = (tenant_id, project_id, route, method, status_code, minute(now))
        self._totals.add(bucket, (1, elapsed_ms))

    def _rows(self, taken: list[tuple[Bucket, Totals, Totals]]) -> str:
        rows = []
        for bucket, (requests, latency_ms_total), _newly in taken:
            tenant_id, project_id, route, method, status_code, bucket_minute = bucket
            rows.append(
                {
                    "id": str(uuid.uuid5(self.process_id, repr(bucket))),
                    "tenant_id": str(tenant_id) if tenant_id is not None else None,
                    "project_id": str(project_id) if project_id is not None else None,
                    "quantity": requests,
                    "emitted_at": bucket_minute.isoformat(),
                    "details": {
                        "route": route,
                        "method": method,
                        "status_code": status_code,
                        "aggregate": "minute",
                        "latency_ms_total": latency_ms_total,
                    },
                }
            )
        return json.dumps(rows)

    def _write(self, taken: list[tuple[Bucket, Totals, Totals]]) -> None:
        from backend.core.db.session import get_control_session

        with get_control_session() as session:
            session.execute(_UPSERT, {"buckets": self._rows(taken)})
            session.commit()

    async def flush(self) -> int:
        """Write every changed bucket in one statement; the number written.

        Buckets are taken and restored on the event loop (``MinuteTotals`` is not
        thread-safe); building the rows and the database write run in a worker
        thread, in a copy of the caller's context (empty in the flush task). A failure
        keeps the buckets for the next flush and re-raises.
        """
        taken = self._totals.take_dirty()
        try:
            if taken:
                await asyncio.to_thread(self._write, taken)
        except BaseException:
            self._totals.restore(taken)
            raise
        self._totals.evict_closed()
        return len(taken)

    def ensure_flushing(self) -> None:
        self._flusher.ensure_running()

    async def shutdown(self) -> None:
        """Flush on graceful stop and end the flush task."""
        self._flusher.stop()
        try:
            await self.flush()
        except Exception:
            logger.exception("api_calls usage could not be flushed at shutdown")


recorder = ApiCallRecorder()


class ApiCallMeteringMiddleware:
    """Count one ``api_calls`` usage unit per billable HTTP request."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            await self.app(scope, _flush_on_shutdown(receive), send)
            return
        if (
            scope["type"] != "http"
            or not settings.metering_enabled
            or scope["method"] in SKIP_METHODS
            or _path_is_skipped(scope["path"])
        ):
            await self.app(scope, receive, send)
            return

        start = time.perf_counter()
        status_code = 500
        elapsed_ms: int | None = None

        async def measured_send(message: Message) -> None:
            nonlocal status_code, elapsed_ms
            if message["type"] == "http.response.start":
                status_code = int(message["status"])
                elapsed_ms = int((time.perf_counter() - start) * 1000)
            await send(message)

        try:
            await self.app(scope, receive, measured_send)
        finally:
            # Contextvars of the outer middlewares are still set here; the
            # authenticated tenant is on the request state.
            try:
                recorder.add(
                    tenant_id=get_request_tenant_id(Request(scope)) or get_tenant_id(),
                    project_id=get_project_id(),
                    route=_route_template(scope),
                    method=scope["method"],
                    status_code=status_code,
                    elapsed_ms=(
                        elapsed_ms
                        if elapsed_ms is not None
                        else int((time.perf_counter() - start) * 1000)
                    ),
                )
                recorder.ensure_flushing()
            except Exception as exc:  # noqa: BLE001 — metering never fails a request
                logger.warning("api_calls metering failed: %s", exc)


def _flush_on_shutdown(receive: Receive) -> Receive:
    """Write counted request usage before the application closes its database."""

    async def wrapped() -> Message:
        message = await receive()
        if message["type"] == "lifespan.shutdown":
            await recorder.shutdown()
        return message

    return wrapped


def _path_is_skipped(path: str) -> bool:
    for prefix in SKIP_PATH_PREFIXES:
        if path == prefix or path.startswith(prefix + "/"):
            return True
    return False


def _route_template(scope: Scope) -> str:
    """Return the FastAPI route template (e.g.
    ``/api/projects/{project_id}/workspace``) when routing
    matched. Falls back to a sentinel when the request hit
    no route — primarily 404s and ASGI lifespan paths."""

    route = scope.get("route")
    template = getattr(route, "path", None)
    if isinstance(template, str) and template:
        return template
    return "<unmatched>"


__all__ = [
    "SKIP_METHODS",
    "SKIP_PATH_PREFIXES",
    "ApiCallMeteringMiddleware",
    "ApiCallRecorder",
    "recorder",
]
