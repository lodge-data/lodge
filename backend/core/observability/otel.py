"""Optional OpenTelemetry tracing integration.

Opt-in by setting ``otel_enabled=true`` + ``otel_endpoint`` to
an OTLP HTTP receiver (e.g. the OpenTelemetry Collector at
``http://otel-collector:4318``). When disabled — the default —
this module is a complete no-op: no SDK init, no auto-
instrumentation wrappers, no import of the OTel packages (the
guarded import means even the module load cost is paid only
when opted in).

Scope:
- FastAPI request spans (per-route, per-method).
- SQLAlchemy query spans (statement + rowcount).
- Redis client spans (command + key prefix).
- HTTPX outbound spans (method + URL).

The OTLP HTTP exporter is used instead of gRPC for simpler ops
— one less port to worry about, one less library to ship. A
Collector deployed as a sidecar accepts HTTP and forwards to
Jaeger / Tempo / Honeycomb / Datadog as configured.

Correlation: the ``correlation_id`` contextvar from
``CorrelationIdMiddleware`` is attached as a span attribute
(``lodge.correlation_id``) so a log line with
``correlation_id=<uuid>`` and a trace span both share the same
token — operators can pivot between logs + traces by that key.
"""

from __future__ import annotations

import logging
from typing import Any

from backend.config import settings

logger = logging.getLogger(__name__)


# Set to the installed ``TracerProvider`` after successful
# ``configure_otel``. Exposed so tests + future callers can
# assert the SDK is wired without reimporting opentelemetry.
_provider: Any = None


def _make_statement_redactor():
    """Construct a SpanProcessor that strips ``db.statement``
    just before the span ends. Protects against PII / secret
    leakage when ``otel_capture_sql_statement`` is OFF — SQL
    literals may contain email addresses, API keys, and user
    input filter values that the operator hasn't audited for
    the receiving OTLP backend.

    Factory-function rather than module-level class so the
    OTel SDK import stays inside ``configure_otel`` (keeping
    the disabled-path cost at zero).
    """
    from opentelemetry.sdk.trace import SpanProcessor

    class _StatementRedactor(SpanProcessor):
        """Runs in the span-end path so earlier processors on
        the chain still see the attribute; exporters downstream
        of this one receive ``[REDACTED]``. Operation name
        (``db.system``, statement category) is untouched so
        latency analysis still works.
        """

        def on_start(self, span, parent_context=None):
            return None

        def on_end(self, span):
            if "db.statement" in span.attributes:
                span._attributes = {**span.attributes, "db.statement": "[REDACTED]"}

        def shutdown(self):
            return None

        def force_flush(self, timeout_millis=30000):
            return True

    return _StatementRedactor()


def configure_otel(app: Any, *, span_processor: Any = None) -> bool:
    """Initialize the OTel SDK + instrument FastAPI, SQLAlchemy,
    Redis, and HTTPX. Idempotent — second call is a no-op.

    ``span_processor`` is an injection point for tests: pass an
    :class:`InMemorySpanExporter`-backed SimpleSpanProcessor to
    capture spans without shipping to a real OTLP collector.
    Production callers leave it ``None`` — the OTLP/HTTP exporter
    is wired up automatically.

    Returns True on successful init, False when skipped
    (disabled via settings or a dependency import failed).
    Catches + logs every error so a misconfigured OTel setup
    can never block app startup.
    """
    global _provider
    if not settings.otel_enabled:
        return False
    if _provider is not None:
        # Already configured — second call likely means a test
        # imported the app module twice. Don't double-register
        # instrumentations.
        return True
    if not settings.otel_endpoint and span_processor is None:
        logger.warning("otel_enabled=true but otel_endpoint is empty; skipping init")
        return False

    try:
        from opentelemetry import trace
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import (
            OTLPSpanExporter,
        )
        from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
        from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
        from opentelemetry.instrumentation.redis import RedisInstrumentor
        from opentelemetry.instrumentation.sqlalchemy import (
            SQLAlchemyInstrumentor,
        )
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor
        from opentelemetry.sdk.trace.sampling import (
            ParentBased,
            TraceIdRatioBased,
        )
    except ImportError as e:
        logger.warning(
            "otel_enabled=true but opentelemetry packages are not installed: %s",
            e,
        )
        return False

    try:
        resource_attrs: dict[str, str] = {
            "service.name": settings.otel_service_name,
        }
        # Parse ``otel_resource_attributes`` as comma-separated
        # ``k=v,k2=v2``. Unparseable pairs are skipped with a
        # warning rather than blocking init.
        raw_attrs = settings.otel_resource_attributes.strip()
        if raw_attrs:
            for pair in raw_attrs.split(","):
                if "=" not in pair:
                    logger.warning(
                        "otel_resource_attributes: skipping malformed pair %r",
                        pair,
                    )
                    continue
                key, _, value = pair.partition("=")
                key = key.strip()
                value = value.strip()
                if key and value:
                    resource_attrs[key] = value

        resource = Resource.create(resource_attrs)
        # Sampling is parent-based so in-process continuation
        # picks up the caller's decision; root spans use the
        # configured ratio.
        ratio = max(0.0, min(1.0, settings.otel_sample_ratio))
        sampler = ParentBased(root=TraceIdRatioBased(ratio))

        provider = TracerProvider(resource=resource, sampler=sampler)
        if not settings.otel_capture_sql_statement:
            provider.add_span_processor(_make_statement_redactor())
        # Test injection: skip the OTLP wiring entirely when the
        # caller supplied their own processor. Production path
        # below installs the batch+OTLP exporter.
        if span_processor is not None:
            provider.add_span_processor(span_processor)
        else:
            # OTLP HTTP endpoint: append ``/v1/traces`` ONLY
            # when the operator gave us a bare host (path empty
            # or just ``/``). A path like ``/otlp`` or
            # ``/custom-prefix`` is kept intact — legit proxy /
            # Ingress rewrites must not get clobbered.
            from urllib.parse import urlparse

            parsed = urlparse(settings.otel_endpoint)
            if parsed.path in ("", "/"):
                endpoint = f"{settings.otel_endpoint.rstrip('/')}/v1/traces"
            else:
                endpoint = settings.otel_endpoint
            exporter = OTLPSpanExporter(endpoint=endpoint)
            provider.add_span_processor(BatchSpanProcessor(exporter))
        trace.set_tracer_provider(provider)

        # Correlation-ID annotation happens inside
        # ``CorrelationIdMiddleware.dispatch`` (that runs AFTER
        # the instrumentor's outer wrapper, so the contextvar
        # is set when we annotate the active span). Attempting
        # it from ``server_request_hook`` here would fire too
        # early — the middleware chain hasn't run yet.
        FastAPIInstrumentor.instrument_app(app)
        # SQLAlchemy instrumentation wraps every engine created
        # after init. ``enable_commenter=True`` stamps the trace
        # id into a SQL comment — no sensitive data there.
        # ``db.statement`` (the full SQL text, including literal
        # values) is governed by :setting:`otel_capture_sql_statement`.
        # When OFF (default), a span-processor filter drops the
        # attribute before export; operation name (e.g. "SELECT
        # users") stays so traces remain useful for latency
        # analysis without leaking WHERE-clause literals.
        SQLAlchemyInstrumentor().instrument(enable_commenter=True)
        RedisInstrumentor().instrument()
        HTTPXClientInstrumentor().instrument()

        _provider = provider
        logger.info(
            "OpenTelemetry enabled: service=%s endpoint=%s ratio=%s",
            settings.otel_service_name,
            endpoint if span_processor is None else "<test-injected>",
            ratio,
        )
        return True
    except Exception:
        logger.exception("failed to configure OpenTelemetry; continuing without traces")
        return False


def is_configured() -> bool:
    """Test-helper: has ``configure_otel`` successfully run?"""
    return _provider is not None


def _reset_for_test() -> None:
    """Test-only: shut down the configured provider + reset
    OTel's global TracerProvider sentinel so the next
    ``configure_otel`` call can install a fresh one. Not for
    production use.

    Why this is needed: ``trace.set_tracer_provider`` is
    guarded against double-install — once a provider is set,
    subsequent calls silently no-op. Without resetting the
    sentinel, back-to-back tests would share a single provider
    + exporter, so a span emitted in test N would show up in
    test N+1's InMemorySpanExporter.
    """
    global _provider
    if _provider is not None:
        try:
            _provider.shutdown()
        except Exception:
            logger.debug("otel provider shutdown failed in _reset_for_test", exc_info=True)
    _provider = None
    # Reset OTel's global-set-once sentinel so the next
    # configure_otel installs a fresh provider.
    try:
        from opentelemetry import trace as _trace

        _trace._TRACER_PROVIDER_SET_ONCE._done = False
        _trace._TRACER_PROVIDER = None
    except Exception:
        logger.debug(
            "otel global provider reset failed in _reset_for_test",
            exc_info=True,
        )
    # Also uninstrument — otherwise a subsequent configure_otel
    # call would find the instrumentations already applied and
    # skip, but the previous provider is gone → spans would
    # attach to nothing. Best-effort; each instrumentor guards
    # its own idempotency.
    try:
        from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
        from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
        from opentelemetry.instrumentation.redis import RedisInstrumentor
        from opentelemetry.instrumentation.sqlalchemy import (
            SQLAlchemyInstrumentor,
        )

        for cls in (
            FastAPIInstrumentor,
            SQLAlchemyInstrumentor,
            RedisInstrumentor,
            HTTPXClientInstrumentor,
        ):
            try:
                cls().uninstrument()
            except Exception:
                pass
    except ImportError:
        pass
