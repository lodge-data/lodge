"""Prometheus metrics setup using prometheus-fastapi-instrumentator.

The instrumentator wraps every API request with request count, latency
histogram, and exception counter. Mounted at `/metrics` (no auth, but
binding it to a private network or putting it behind a reverse proxy
basic-auth is the operator's responsibility).
"""

from __future__ import annotations

import logging
import re
from collections import OrderedDict

from fastapi import FastAPI
from starlette.requests import Request

from backend.config import settings

logger = logging.getLogger(__name__)

_HANDLER_MEMO_LIMIT = 4096
_UUID_SEGMENT = re.compile(
    r"/[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}(?=/|$)"
)


def _patch_instrumentator_route_lookup() -> None:
    from prometheus_fastapi_instrumentator.middleware import (
        PrometheusInstrumentatorMiddleware,
    )

    if getattr(PrometheusInstrumentatorMiddleware, "_lodge_safe_route_lookup", False):
        return

    original_get_handler = PrometheusInstrumentatorMiddleware._get_handler
    # The lookup matches the request against every route in order (hundreds of
    # regular expressions) before the router does the same again. Its answer is a
    # metrics label that depends only on the method and path (the route is not yet
    # resolved when the instrumentator asks), so repeated requests reuse it from a
    # bounded least-recently-used memo; a path evicted is looked up again. A UUID
    # segment names an object, never a route, so every id of one route shares an
    # entry (the templated label is the same for all of them).
    handlers: OrderedDict[tuple[str, str, str, str], tuple[str, bool]] = OrderedDict()

    def safe_get_handler(
        self: PrometheusInstrumentatorMiddleware, request: Request
    ) -> tuple[str, bool]:
        scope = request.scope
        path = _UUID_SEGMENT.sub("/{id}", scope["path"])
        key = (scope["type"], scope.get("method", ""), scope.get("root_path", ""), path)
        known = handlers.get(key)
        if known is not None:
            handlers.move_to_end(key)
            return known
        try:
            handler = original_get_handler(self, request)
        except AttributeError as exc:
            if "_IncludedRouter" not in str(exc) and "path" not in str(exc):
                raise
            logger.debug(
                "Prometheus route lookup fell back for %s %s",
                request.method,
                request.url.path,
                exc_info=True,
            )
            return request.url.path, False
        handlers[key] = handler
        if len(handlers) > _HANDLER_MEMO_LIMIT:
            handlers.popitem(last=False)
        return handler

    setattr(PrometheusInstrumentatorMiddleware, "_get_handler", safe_get_handler)
    setattr(PrometheusInstrumentatorMiddleware, "_lodge_safe_route_lookup", True)


def configure_metrics(app: FastAPI) -> bool:
    """Mount the /metrics endpoint if metrics are enabled.

    Returns True if metrics were enabled, False otherwise. Catches
    import errors so the app still starts if the optional dependency
    is missing for any reason.
    """
    if not settings.metrics_enabled:
        return False

    try:
        from prometheus_fastapi_instrumentator import Instrumentator
    except ImportError:
        logger.warning(
            "metrics_enabled=true but prometheus-fastapi-instrumentator is "
            "not installed; /metrics will not be available"
        )
        return False

    _patch_instrumentator_route_lookup()
    instrumentator = Instrumentator(
        # Exact application codes distinguish auth failures (401), throttling
        # (429), and server errors. The route label is templated, so the
        # additional status values remain bounded. Edge-only codes such as
        # nginx 499 remain available in the timed access log.
        should_group_status_codes=False,
        should_ignore_untemplated=False,
        should_respect_env_var=False,
        # Streaming responses may remain connected for minutes by design.
        # Measure request handling through response headers so SSE lifetime
        # cannot masquerade as slow API work in either latency histogram.
        should_exclude_streaming_duration=True,
        excluded_handlers=["/metrics", "/healthz/.*"],
    )
    # The library default of (0.1, 0.5, 1) caps the per-route histogram at
    # 1s, so route-level quantiles flatline at exactly 1.0 during a real
    # slowdown — the moment they matter most. These buckets keep per-route
    # cardinality modest (9 buckets) while resolving the 1-30s range where
    # sluggishness investigations live. The unlabeled
    # http_request_duration_highr_seconds histogram keeps its rich default
    # buckets for precise overall quantiles.
    instrumentator.instrument(
        app,
        latency_lowr_buckets=(0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30),
    )
    from backend.core.observability.branch_run_stage_collector import (
        register_branch_run_stage_collector,
    )
    from backend.core.observability.main_compaction_collector import (
        register_main_compaction_collector,
    )
    from backend.core.observability.materialization_stage_collector import (
        register_materialization_stage_collector,
    )

    register_materialization_stage_collector()
    register_branch_run_stage_collector()
    register_main_compaction_collector()
    from backend.core.observability.table_health_collector import register_table_health_collector

    register_table_health_collector()
    from backend.core.observability.metrics_export import expose_metrics

    expose_metrics(app)
    logger.info("Prometheus metrics mounted at /metrics")
    return True
