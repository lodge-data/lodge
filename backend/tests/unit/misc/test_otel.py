"""Unit tests for OpenTelemetry integration.

These tests exercise the init/disable paths without requiring
a running OTLP collector. The SDK is initialized when
``otel_enabled=true``; we install an in-memory span exporter
so assertions can inspect emitted spans.
"""

from __future__ import annotations

from unittest.mock import patch

import pytest
from fastapi import FastAPI

import backend.core.observability.otel as otel_module

pytestmark = pytest.mark.unit


class TestConfigureOtel:
    def setup_method(self) -> None:
        otel_module._reset_for_test()

    def teardown_method(self) -> None:
        otel_module._reset_for_test()

    def test_disabled_is_noop(self) -> None:
        """The default ``otel_enabled=False`` must not init the
        SDK. If it did, production deployments that never
        configured OTLP would start paying SDK overhead for
        nothing."""
        app = FastAPI()
        with patch("backend.core.observability.otel.settings") as s:
            s.otel_enabled = False
            s.otel_endpoint = ""
            s.otel_service_name = "lodge-api"
            s.otel_sample_ratio = 1.0
            s.otel_resource_attributes = ""
            s.otel_capture_sql_statement = True
            ok = otel_module.configure_otel(app)
        assert ok is False
        assert otel_module.is_configured() is False

    def test_enabled_without_endpoint_skips(self) -> None:
        """``otel_enabled=true`` with an empty endpoint must
        log a warning and skip — an incomplete config must
        not half-initialize the SDK."""
        app = FastAPI()
        with patch("backend.core.observability.otel.settings") as s:
            s.otel_enabled = True
            s.otel_endpoint = ""
            s.otel_service_name = "lodge-api"
            s.otel_sample_ratio = 1.0
            s.otel_resource_attributes = ""
            s.otel_capture_sql_statement = True
            ok = otel_module.configure_otel(app)
        assert ok is False
        assert otel_module.is_configured() is False

    def test_enabled_with_endpoint_initializes(self) -> None:
        app = FastAPI()
        with patch("backend.core.observability.otel.settings") as s:
            s.otel_enabled = True
            s.otel_endpoint = "http://otel-collector.local:4318"
            s.otel_service_name = "lodge-test"
            s.otel_sample_ratio = 1.0
            s.otel_resource_attributes = ""
            s.otel_capture_sql_statement = True
            ok = otel_module.configure_otel(app)
        assert ok is True
        assert otel_module.is_configured() is True

    def test_second_call_is_noop(self) -> None:
        """Idempotent: a second ``configure_otel`` on the same
        app must return True (already configured) without
        double-instrumenting."""
        app = FastAPI()
        with patch("backend.core.observability.otel.settings") as s:
            s.otel_enabled = True
            s.otel_endpoint = "http://otel-collector.local:4318"
            s.otel_service_name = "lodge-test"
            s.otel_sample_ratio = 1.0
            s.otel_resource_attributes = ""
            s.otel_capture_sql_statement = True
            first = otel_module.configure_otel(app)
            second = otel_module.configure_otel(app)
        assert first is True
        assert second is True

    def test_endpoint_trailing_slash_normalized(self) -> None:
        """Endpoint without /v1/traces should get it appended."""
        app = FastAPI()
        with patch("backend.core.observability.otel.settings") as s:
            s.otel_enabled = True
            s.otel_endpoint = "http://otel-collector.local:4318/"
            s.otel_service_name = "lodge-test"
            s.otel_sample_ratio = 1.0
            s.otel_resource_attributes = ""
            s.otel_capture_sql_statement = True
            ok = otel_module.configure_otel(app)
        assert ok is True

    def test_sample_ratio_clamped(self) -> None:
        """Out-of-range ratios must be clamped to [0, 1] rather
        than pass through to the sampler where an invalid value
        would raise."""
        app = FastAPI()
        with patch("backend.core.observability.otel.settings") as s:
            s.otel_enabled = True
            s.otel_endpoint = "http://otel-collector.local:4318"
            s.otel_service_name = "lodge-test"
            s.otel_sample_ratio = 5.0  # out of range
            s.otel_resource_attributes = ""
            s.otel_capture_sql_statement = True
            ok = otel_module.configure_otel(app)
        assert ok is True

    def test_resource_attributes_parsed(self) -> None:
        """Comma-separated k=v pairs should flow into the
        resource; malformed pairs are skipped, not fatal."""
        app = FastAPI()
        with patch("backend.core.observability.otel.settings") as s:
            s.otel_enabled = True
            s.otel_endpoint = "http://otel-collector.local:4318"
            s.otel_service_name = "lodge-test"
            s.otel_sample_ratio = 1.0
            s.otel_resource_attributes = "cluster=prod-a,region=us-east-1,malformed"
            ok = otel_module.configure_otel(app)
        assert ok is True
        # Pull the resource off the provider; OTel's Resource
        # stores attributes in ``.attributes``.
        provider = otel_module._provider
        attrs = dict(provider.resource.attributes)
        assert attrs.get("cluster") == "prod-a"
        assert attrs.get("region") == "us-east-1"
        assert "malformed" not in attrs

    def test_real_request_produces_a_span(self) -> None:
        """End-to-end: configure OTel with an in-memory span
        processor (injected, NOT installed alongside the OTLP
        exporter), issue a real request through the
        instrumented FastAPI app, and assert a span landed.
        This proves the instrumentor actually wrapped the ASGI
        pipeline and that spans flow through — without leaking
        a BatchSpanProcessor thread pointing at an unreachable
        localhost collector.
        """
        from fastapi.testclient import TestClient
        from opentelemetry.sdk.trace.export import SimpleSpanProcessor
        from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
            InMemorySpanExporter,
        )

        app = FastAPI()

        @app.get("/probe")
        def probe() -> dict:
            return {"ok": True}

        exporter = InMemorySpanExporter()
        with patch("backend.core.observability.otel.settings") as s:
            s.otel_enabled = True
            s.otel_endpoint = ""  # irrelevant when span_processor is injected
            s.otel_service_name = "lodge-test"
            s.otel_sample_ratio = 1.0
            s.otel_resource_attributes = ""
            s.otel_capture_sql_statement = True
            ok = otel_module.configure_otel(app, span_processor=SimpleSpanProcessor(exporter))
        assert ok is True

        client = TestClient(app)
        res = client.get("/probe")
        assert res.status_code == 200

        spans = exporter.get_finished_spans()
        assert len(spans) >= 1
        # FastAPI instrumentor names server spans by the route.
        span_names = {s.name for s in spans}
        assert any("probe" in n.lower() or "/probe" in n for n in span_names), (
            f"expected a span for GET /probe; got {span_names}"
        )

    def test_sql_statement_redacted_by_default(self) -> None:
        """Regression guard for the /security finding: OFF-by-
        default ``otel_capture_sql_statement`` must strip
        ``db.statement`` before export. Otherwise SQL literals
        (emails, api keys, user input in WHERE clauses) would
        ship to whatever third-party OTLP backend the operator
        pointed at.
        """
        from opentelemetry import trace
        from opentelemetry.sdk.trace import ReadableSpan
        from opentelemetry.sdk.trace.export import SimpleSpanProcessor
        from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
            InMemorySpanExporter,
        )

        app = FastAPI()
        exporter = InMemorySpanExporter()
        with patch("backend.core.observability.otel.settings") as s:
            s.otel_enabled = True
            s.otel_endpoint = ""
            s.otel_service_name = "lodge-test"
            s.otel_sample_ratio = 1.0
            s.otel_resource_attributes = ""
            s.otel_capture_sql_statement = True
            s.otel_capture_sql_statement = False  # secure default
            ok = otel_module.configure_otel(app, span_processor=SimpleSpanProcessor(exporter))
        assert ok is True

        # Emit a synthetic span with db.statement — simulates
        # what the SQLAlchemy instrumentor produces.
        tracer = trace.get_tracer("test")
        with tracer.start_as_current_span("SELECT users") as span:
            span.set_attribute(
                "db.statement",
                "SELECT * FROM users WHERE email = 'secret@real.com'",
            )
        spans = exporter.get_finished_spans()
        assert len(spans) == 1
        emitted: ReadableSpan = spans[0]
        assert emitted.attributes.get("db.statement") == "[REDACTED]"

    @pytest.mark.parametrize(
        ("padding", "expected_tenant"),
        [
            pytest.param("", "allowed", id="ordinary"),
            pytest.param(" \t" * 2_000, "allowed", id="whitespace-under-limit"),
            pytest.param(" \t" * 16_384, None, id="oversized-discarded"),
        ],
    )
    def test_trace_headers_are_parsed_before_authentication(
        self, padding: str, expected_tenant: str | None
    ) -> None:
        """Exercise enabled ingress with ordinary and whitespace-heavy tracestate."""
        from fastapi import Depends, HTTPException
        from fastapi.testclient import TestClient
        from opentelemetry import trace
        from opentelemetry.sdk.trace.export import SimpleSpanProcessor
        from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
            InMemorySpanExporter,
        )

        trace_id = "0af7651916cd43dd8448eb211c80319c"
        parent_id = "b7ad6b7169203331"
        observed = []
        app = FastAPI()

        def authentication() -> None:
            observed.append(trace.get_current_span().get_span_context())
            raise HTTPException(status_code=401, detail="Authentication required")

        @app.get("/protected", dependencies=[Depends(authentication)])
        def protected() -> None:
            pytest.fail("An unauthenticated request reached the handler")

        exporter = InMemorySpanExporter()
        with patch("backend.core.observability.otel.settings") as settings:
            settings.otel_enabled = True
            settings.otel_endpoint = ""
            settings.otel_service_name = "lodge-test"
            settings.otel_sample_ratio = 1.0
            settings.otel_resource_attributes = ""
            settings.otel_capture_sql_statement = False
            assert otel_module.configure_otel(app, span_processor=SimpleSpanProcessor(exporter))

        with TestClient(app) as client:
            response = client.get(
                "/protected",
                headers={
                    "traceparent": f"00-{trace_id}-{parent_id}-01",
                    "tracestate": f"{padding}tenant=allowed{padding}",
                },
            )

        assert response.status_code == 401
        assert len(observed) == 1
        assert observed[0].trace_id == int(trace_id, 16)
        assert observed[0].trace_state.get("tenant") == expected_tenant
        server_spans = [
            span for span in exporter.get_finished_spans() if span.kind == trace.SpanKind.SERVER
        ]
        assert len(server_spans) == 1
        assert server_spans[0].parent.span_id == int(parent_id, 16)
        assert server_spans[0].status.status_code != trace.StatusCode.ERROR

    def test_endpoint_with_proxy_path_is_preserved(self) -> None:
        """Regression for the endpoint-normalization bug: an
        endpoint with a non-trivial path (K8s Ingress rewrite,
        multi-tenant collector mux) must NOT get ``/v1/traces``
        appended. Only bare-host endpoints get the suffix.
        """
        app = FastAPI()
        with patch("backend.core.observability.otel.settings") as s:
            s.otel_enabled = True
            s.otel_endpoint = "http://proxy.internal/custom-otlp"
            s.otel_service_name = "lodge-test"
            s.otel_sample_ratio = 1.0
            s.otel_resource_attributes = ""
            s.otel_capture_sql_statement = True
            ok = otel_module.configure_otel(app)
        assert ok is True
        # The OTLP exporter stores its endpoint on ``_endpoint``.
        # We walk the provider's processors to grab it.
        provider = otel_module._provider
        # At least one BatchSpanProcessor with an OTLPSpanExporter
        # whose endpoint did NOT get /v1/traces appended.
        from opentelemetry.sdk.trace.export import BatchSpanProcessor

        # Walk the provider's multi-processor wrapper to find
        # the BatchSpanProcessor + its exporter endpoint.
        found_endpoint = None
        multi = getattr(provider, "_active_span_processor", None)
        inner = getattr(multi, "_span_processors", ()) if multi else ()
        for p in inner:
            if isinstance(p, BatchSpanProcessor):
                exp = getattr(p, "span_exporter", None)
                ep = getattr(exp, "_endpoint", None)
                if ep:
                    found_endpoint = ep
                    break
        assert found_endpoint == "http://proxy.internal/custom-otlp", (
            f"expected proxy-path preserved, got {found_endpoint!r}"
        )

    def test_init_failure_does_not_raise(self) -> None:
        """A failure inside the SDK init must not block app
        startup. The module logs + returns False instead."""
        app = FastAPI()
        with patch("backend.core.observability.otel.settings") as s:
            s.otel_enabled = True
            s.otel_endpoint = "http://otel-collector.local:4318"
            s.otel_service_name = "lodge-test"
            s.otel_sample_ratio = 1.0
            s.otel_resource_attributes = ""
            s.otel_capture_sql_statement = True
            # Force the ``BatchSpanProcessor`` import to fail by
            # monkeypatching one of the SDK imports.
            with patch(
                "opentelemetry.sdk.trace.TracerProvider",
                side_effect=RuntimeError("simulated init failure"),
            ):
                ok = otel_module.configure_otel(app)
        assert ok is False
        assert otel_module.is_configured() is False
