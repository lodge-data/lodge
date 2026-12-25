import logging
import os

import anyio
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from starlette.middleware.sessions import SessionMiddleware

# Import @asset registrations on app startup so each module's
# @asset decorator runs and populates the registry. Without this,
# the sensor dispatcher has no registered producers to invoke.
import backend.modules.asset_graph.assets  # noqa: F401, E402

# Import sensor registrations on app startup so the dispatcher's
# pattern-match registry is populated.
import backend.modules.asset_graph.sensors.concrete  # noqa: F401, E402
from backend.api.admin.tenant_ai_setup import register_ai_not_configured_refusal
from backend.api.auth.tenant_capabilities import register_tenant_capability_refusal
from backend.api.free_limits import free_ai_refusal, register_free_storage_refusal
from backend.api.library.destination_errors import register_destination_refusal
from backend.api.oauth.cors import OAuthEndpointCorsMiddleware
from backend.api.public_apps.cors import PublicAppCorsMiddleware
from backend.api.public_openapi import register_public_openapi
from backend.api.realtime.proxy import router as realtime_proxy_router
from backend.app_lifespan import lifespan
from backend.app_routers import register_api_routers
from backend.config import settings
from backend.core.enterprise_hooks import register_enterprise_middleware
from backend.core.jobs.work_priority import InteractiveRequestMiddleware
from backend.core.middleware.api_cache import ApiCacheMiddleware
from backend.core.middleware.authz_memo import AuthzMemoMiddleware
from backend.core.middleware.correlation_id import CorrelationIdMiddleware
from backend.core.middleware.gateway_db_budget import (
    GatewayDbBudgetMiddleware,
    register_database_budget_refusal,
)
from backend.core.middleware.memory_pressure import MemoryPressureMiddleware
from backend.core.middleware.project_branch_context import ProjectBranchContextMiddleware
from backend.core.middleware.project_context import ProjectContextMiddleware
from backend.core.middleware.public_errors import PublicErrorMiddleware
from backend.core.middleware.resource_metering import ResourceMeteringMiddleware
from backend.core.middleware.server_timing import ServerTimingMiddleware
from backend.core.middleware.tenant_context import TenantContextMiddleware
from backend.core.middleware.workbook_request_limits import WorkbookRequestLimitMiddleware
from backend.core.observability.logging import configure_logging
from backend.core.observability.metrics import configure_metrics
from backend.core.observability.openapi import configure_openapi
from backend.core.observability.otel import configure_otel
from backend.core.observability.sentry import configure_sentry
from backend.core.ops.spend_gate import SpendLimitExceededError
from backend.core.security.malware import MalwareScanError
from backend.core.security.sql_safety import InvalidIdentifierError
from backend.modules.analytics.middleware import AnalyticsErrorMiddleware
from backend.modules.ontology.source_writeback.execute import SourceWritebackRefused
from backend.modules.permissions.data_access.operation_gate import FieldWriteRefused
from backend.modules.tenants.self_serve import check_signup_origin

# Configure structured logging and Sentry BEFORE constructing the FastAPI
# app so any errors during route registration are captured.
configure_logging()

logger = logging.getLogger("lodge")


def _load_boot_settings_overrides() -> None:
    """Apply DB-backed settings needed during app construction.

    Most persisted settings can load in lifespan startup, but tracing and
    error-reporting are configured while this module is imported. Loading here
    lets admin-saved observability settings take effect after a process restart.
    First boot before migrations may not have the settings table yet, so this is
    deliberately fail-open; lifespan runs the normal load again after migrations.
    """
    try:
        from backend.app_database import session_factory
        from backend.core.settings.store import load_overrides, note_overrides_loaded

        with session_factory() as session:
            load_overrides(session)
            note_overrides_loaded(session)
    except Exception:
        logger.debug("Settings overrides unavailable during app construction", exc_info=True)


_load_boot_settings_overrides()
configure_sentry()

app = FastAPI(
    title=settings.app_name,
    description=(
        "Lodge is an operational data platform. The HTTP API "
        "is the same surface the web UI consumes; there is no separate "
        "'public API'. External integrations authenticate either with a "
        "session cookie (browser flow) or with an API key "
        "(`Authorization: Bearer exk_...`, issued via the admin UI). "
        "See `docs/architecture/api.md` in the repo for integrator guidance."
    ),
    version=settings.api_version,
    contact={"name": "Lodge", "url": "https://github.com/lodge-data/lodge"},
    debug=settings.debug,
    lifespan=lifespan,
    # Mount docs under /api/* so they fall through nginx's existing
    # /api/ proxy. The default top-level paths (/docs, /openapi.json)
    # would land in the SPA catch-all and bounce to /research.
    docs_url="/api/docs",
    redoc_url="/api/redoc",
    openapi_url="/api/openapi.json",
    swagger_ui_oauth2_redirect_url="/api/docs/oauth2-redirect",
)
configure_openapi(app)


register_destination_refusal(app)
register_database_budget_refusal(app)
register_tenant_capability_refusal(app)
register_ai_not_configured_refusal(app)
register_free_storage_refusal(app)


@app.exception_handler(MalwareScanError)
async def _malware_scan_error(_request: Request, exc: MalwareScanError) -> JSONResponse:
    return JSONResponse(status_code=exc.status_code, content={"detail": str(exc)})


@app.exception_handler(SpendLimitExceededError)
async def _spend_limit_exceeded_handler(
    _request: Request, exc: SpendLimitExceededError
) -> JSONResponse:
    """Render a spend refusal as 429 rather than a 500.

    Registered globally instead of per-route: the gate lives at the LLM
    credential chokepoint, so it can surface on any route that reaches an
    LLM, including ones written after this handler. A hand-maintained
    per-route mapping would leave the newest route returning "Internal
    Server Error" for an ordinary, expected billing condition.

    ``detail`` matches the shape every other error on this API uses; the
    structured ``refusal`` rides alongside so a client can branch on
    which cap tripped without parsing prose.

    Both come from the refusal's client-safe projection, NOT ``str(exc)``
    — the exception text names the tenant's spend against its cap, and
    that figure is admin-gated on every route that reports it. Any
    member of the tenant can trigger this response.
    """
    free = free_ai_refusal(exc)
    if free is not None:
        return free
    payload = exc.refusal.as_event_payload()
    return JSONResponse(
        status_code=429,
        content={"detail": exc.refusal.client_message, "refusal": payload},
    )


@app.exception_handler(FieldWriteRefused)
async def _field_write_refused(_request: Request, exc: FieldWriteRefused) -> JSONResponse:
    """Answer a write to fields the caller may not change with a 403 naming them.

    Raised only after the caller was admitted to write the record itself, so
    the response discloses nothing beyond the field names they sent. Global,
    because the gate sits under every profile, property and operation write.
    """
    return JSONResponse(status_code=403, content={"detail": exc.as_detail()})


@app.exception_handler(SourceWritebackRefused)
async def _source_writeback_refused(_request: Request, exc: SourceWritebackRefused) -> JSONResponse:
    """Answer an edit that cannot reach the source it came from with a 409.

    Every Lodge edit of a source-backed property is written back to its source
    or refused before anything changes. Global, because the check sits under
    every edit path (profiles, operation runs, accepted proposals, time series),
    including ones written later.
    """
    return JSONResponse(status_code=409, content={"detail": exc.detail()})


@app.exception_handler(InvalidIdentifierError)
async def _invalid_identifier(_request: Request, exc: InvalidIdentifierError) -> JSONResponse:
    """Answer a request-supplied name that is not a safe SQL identifier with 422.

    The guard sits under dozens of routes; a handler here keeps every one of
    them, including routes written later, from reporting "Internal Server
    Error" for a caller's typo.
    """
    return JSONResponse(status_code=422, content={"detail": str(exc)})


@app.exception_handler(PoolTimeoutError)
async def _database_pool_busy(_request: Request, exc: PoolTimeoutError) -> JSONResponse:
    """Answer a database pool that stayed full for its whole wait with 503.

    ``QueuePool limit ... connection timed out`` means every connection was
    lent out for ``database_pool_timeout`` seconds, so the request never
    reached a query. That is overload, not a server fault: it must say so and
    carry ``Retry-After``, so a client backs off and retries a read instead of
    reporting "Internal Server Error". The pool statistics stay in the log,
    never in the body.
    """
    logger.warning("Database pool exhausted: %s", exc)
    return JSONResponse(
        status_code=503,
        content={"detail": "The service is busy. Retry shortly."},
        headers={"Retry-After": "1"},
    )


# Mount Prometheus /metrics if metrics_enabled. Must run before
# add_middleware so the instrumentator can install its own middleware.
configure_metrics(app)

# Initialize OpenTelemetry tracing when ``otel_enabled=true``.
# Also runs before middleware registration so the FastAPI
# instrumentor can wrap the ASGI app before CORS / session
# middleware stacks on top. No-op when disabled.
configure_otel(app)

# API-call metering. Registered FIRST so it lands
# innermost in the wrapping chain — the Tenant / Project /
# Correlation contextvars set by their outer dispatch are
# still alive when this middleware records on the response
# path. No-op when ``metering_enabled=false`` (default).
register_enterprise_middleware(app)
# Raw internal error text (SQL, driver exceptions, tracebacks, provider JSON)
# never reaches a person: every finished JSON answer is checked here, inside
# the layers that log or meter it, so they still see the real status.
app.add_middleware(PublicErrorMiddleware)
# PostHog 5xx and exception reporting. Inside the tenant middleware, so the
# admitted tenant is on the request state when the response comes back.
app.add_middleware(AnalyticsErrorMiddleware)
app.add_middleware(ResourceMeteringMiddleware)
app.add_middleware(WorkbookRequestLimitMiddleware)

check_signup_origin()
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
# External apps' public routes answer CORS for each app's own allowed origins.
# Added after (so outside) the deployment's CORS layer, which would refuse a
# preflight from an origin it does not know.
app.add_middleware(PublicAppCorsMiddleware)
# Cookie-free OAuth endpoints (discovery, registration, token, revocation)
# answer browser-based MCP clients from any origin; see backend/api/oauth/cors.py.
app.add_middleware(OAuthEndpointCorsMiddleware)

# Correlation ID middleware: reads X-Correlation-Id header or mints a
# fresh UUID, stores in a contextvar so the JSON log formatter and
# Sentry before_send can attach it to every record for this request.
app.add_middleware(CorrelationIdMiddleware)

# Work a request enqueues was started by a person who is waiting on it, so
# shared worker queues take it ahead of timer-started work.
app.add_middleware(InteractiveRequestMiddleware)

# Tenant context middleware: reads X-Tenant-Id header and exposes it via
# a contextvar for downstream tenant-scoped queries.
app.add_middleware(TenantContextMiddleware)

# Authorization memo scope: project authorization is resolved several times per
# request (route gate, compliance gate, workspace resolver, per-item checks), and
# this makes the repeats free. Inert outside a scope, and cleared by every grant
# mutation, so a revoke inside a request cannot be served a stale decision.
app.add_middleware(AuthzMemoMiddleware)

# Project context middleware extracts project_id from
# the URL path or query + exposes it via a contextvar so the
# JSON logger can emit it alongside correlation_id on every log
# line emitted during the request. Observation-only — the
# authoritative access check still lives in verify_project_access.
app.add_middleware(ProjectContextMiddleware)

# Project branch context is shared across workspace, ontology, tables, and
# automation APIs so every surface sees one Live-plus-overlay environment.
app.add_middleware(ProjectBranchContextMiddleware)

# SessionMiddleware needed for OIDC state and connector OAuth flows.

app.add_middleware(
    SessionMiddleware,
    secret_key=settings.secret_key,
    https_only=settings.cookie_secure,
)

# Near its memory limit a replica serves fewer requests at once instead of
# being OOM-killed with all of them (see backend/core/middleware/memory_pressure.py).
# Outside every route-level layer, so a refused request does no work.
app.add_middleware(MemoryPressureMiddleware)

# API answers depend on who asks, so the browser must not answer them from its
# cache (see backend/core/middleware/api_cache.py). Outside every route-level
# layer, so it also marks refusals raised before a route runs.
app.add_middleware(ApiCacheMiddleware)

# Bound every gateway-proxied request's database work to just under nginx's
# deadline, and cancel it when the caller leaves (see
# backend/core/middleware/gateway_db_budget.py). Outside every layer that wraps
# ``receive``, so it sees the server's disconnect directly.
app.add_middleware(GatewayDbBudgetMiddleware)

# Outermost, so the figure covers every other middleware on the way in.
app.add_middleware(ServerTimingMiddleware)

register_api_routers(app)
app.include_router(realtime_proxy_router)
register_public_openapi(app)


@app.get("/healthz/live")
async def healthz_live() -> dict:
    """Liveness probe: returns 200 if the process is up.

    Does not touch DB or Redis. Use this for orchestrator restart
    decisions (kubelet, Docker healthcheck) — failing it should mean
    "kill the container", and that's only true when the process is
    truly hung, not when a downstream dependency blips.
    """
    return {"status": "ok"}


# The readiness probe's own threads. Sync routes share FastAPI's default
# threadpool; when slow requests hold every one of its tokens, a probe queued
# behind them would report a busy replica as dead and stop releases staging.
_READINESS_THREADS = anyio.CapacityLimiter(2)


def _probe_dependencies() -> None:
    from sqlalchemy import text

    from backend.core.clients.redis import get_redis
    from backend.core.db.session import get_control_session

    # The control pool, not the request pool: a replica whose request pool is
    # fully checked out is busy, not unreachable.
    with get_control_session() as session:
        session.execute(text("SELECT 1"))
    get_redis().ping()


@app.get("/healthz/ready")
async def healthz_ready() -> dict:
    """Readiness probe: returns 200 only if DB and Redis are reachable.

    Use this for load-balancer membership decisions — failing it should
    mean "stop sending traffic, but keep the process alive". This DOES
    touch DB and Redis, so don't poll it more than every few seconds.
    The blocking probe runs on its own threads so it never stalls the
    event loop and never waits behind request handlers.
    """
    await anyio.to_thread.run_sync(_probe_dependencies, limiter=_READINESS_THREADS)
    return {"status": "ready"}


# Serve frontend static files if the directory exists (production and core
# Compose builds). Falls back to index.html for client-side SPA routes while
# keeping API/system prefixes strictly 404 on unknown paths.
_STATIC_DIR = "/app/static"
_SPA_EXCLUDED_PREFIXES = (
    "api/",
    "healthz",
    "metrics",
    "mcp",
    "oauth",
    "openapi.json",
    "docs",
    "redoc",
)


class _SPAStaticFiles(StaticFiles):
    async def get_response(self, path: str, scope):  # type: ignore[override]
        from starlette.exceptions import HTTPException as StarletteHTTPException

        try:
            return await super().get_response(path, scope)
        except StarletteHTTPException as exc:
            if exc.status_code == 404 and not any(
                path == prefix.rstrip("/") or path.startswith(prefix)
                for prefix in _SPA_EXCLUDED_PREFIXES
            ):
                return await super().get_response("index.html", scope)
            raise


if os.path.isdir(_STATIC_DIR):
    app.mount("/", _SPAStaticFiles(directory=_STATIC_DIR, html=True), name="static")
