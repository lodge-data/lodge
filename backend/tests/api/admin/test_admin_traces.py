"""Integration tests for /api/admin/observability/traces."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from backend.config import settings

pytestmark = pytest.mark.integration


class TestTracesStatus:
    def test_admin_gets_current_otel_config(self, admin_client: TestClient) -> None:
        res = admin_client.get("/api/admin/observability/traces")
        assert res.status_code == 200, res.text
        body = res.json()
        # Shape pinned so the admin UI can rely on every field.
        assert set(body.keys()) >= {
            "otel_enabled",
            "otel_endpoint",
            "service_name",
            "sample_ratio",
            "capture_sql_statement",
            "resource_attributes",
            "trace_viewer_url",
            "actively_shipping",
        }
        # service_name falls back to the product default when the
        # operator hasn't overridden.
        assert body["service_name"]

    def test_actively_shipping_false_when_endpoint_empty(
        self, admin_client: TestClient, monkeypatch
    ) -> None:
        """Without an OTLP endpoint configured, the derived
        ``actively_shipping`` flag must be False even if the
        operator accidentally set ``otel_enabled=True``. The UI
        gates the "traces are flowing" banner on this field."""
        monkeypatch.setattr(settings, "otel_enabled", True)
        monkeypatch.setattr(settings, "otel_endpoint", "   ")
        res = admin_client.get("/api/admin/observability/traces")
        assert res.status_code == 200
        assert res.json()["actively_shipping"] is False

    def test_actively_shipping_true_when_enabled_and_endpoint_set(
        self, admin_client: TestClient, monkeypatch
    ) -> None:
        monkeypatch.setattr(settings, "otel_enabled", True)
        monkeypatch.setattr(
            settings,
            "otel_endpoint",
            "http://otel-collector:4318",
        )
        res = admin_client.get("/api/admin/observability/traces")
        assert res.json()["actively_shipping"] is True

    def test_trace_viewer_url_surfaces_when_configured(
        self, admin_client: TestClient, monkeypatch
    ) -> None:
        """Operators point ``LODGE_OTEL_TRACE_VIEWER_URL`` at
        their external Jaeger/Tempo/Honeycomb URL. The admin UI
        renders a link only when non-empty — pin the shape."""
        monkeypatch.setattr(
            settings,
            "otel_trace_viewer_url",
            "https://jaeger.internal.example.com/search",
        )
        res = admin_client.get("/api/admin/observability/traces")
        assert res.json()["trace_viewer_url"] == "https://jaeger.internal.example.com/search"

    def test_returns_disabled_config_shape_for_ui_preview(
        self, admin_client: TestClient, monkeypatch
    ) -> None:
        """When OTel is disabled the UI still renders the
        configured endpoint + service name so operators can
        verify the values BEFORE flipping the flag. Regression
        guard: an early-return on ``otel_enabled=False`` would
        make the admin page permanently blank."""
        monkeypatch.setattr(settings, "otel_enabled", False)
        monkeypatch.setattr(settings, "otel_endpoint", "http://preview-otel:4318")
        res = admin_client.get("/api/admin/observability/traces")
        body = res.json()
        assert body["otel_enabled"] is False
        assert body["otel_endpoint"] == "http://preview-otel:4318"
        assert body["actively_shipping"] is False

    def test_capture_sql_statement_defaults_false(self, admin_client: TestClient) -> None:
        """Secure-by-default regression guard: the SQL
        redaction flag defaults False. If this ever flipped to
        True by accident, the admin UI would signal operators
        that full SQL is flowing to the OTLP receiver."""
        res = admin_client.get("/api/admin/observability/traces")
        assert res.json()["capture_sql_statement"] is False


class TestAuthorization:
    def test_non_admin_rejected(self, user_client: TestClient) -> None:
        """The endpoint leaks network topology (collector URL,
        service identity, resource attrs) — admin-only. Assert
        exactly 403 to prove the ``require_admin`` guard fires;
        accepting 401 would let a broken user_client fixture
        pass the test without actually exercising the authz
        guard."""
        res = user_client.get("/api/admin/observability/traces")
        assert res.status_code == 403, res.text

    def test_unauthenticated_rejected(self, client: TestClient) -> None:
        res = client.get("/api/admin/observability/traces")
        assert res.status_code == 401


class TestTraceViewerUrlValidation:
    def test_rejects_javascript_scheme(self) -> None:
        """Regression guard for the XSS precondition: the admin
        UI renders ``trace_viewer_url`` as an ``<a href>``. Any
        non-http(s) scheme (javascript:, data:, vbscript:) must
        be rejected at config-load time so it never reaches the
        response envelope. Matches the pattern applied to every
        other operator URL in the codebase."""
        import pydantic
        import pytest as _pt

        from backend.config import Settings

        with _pt.raises(pydantic.ValidationError):
            Settings(otel_trace_viewer_url="javascript:alert(1)")

    def test_accepts_https_url(self) -> None:
        from backend.config import Settings

        s = Settings(otel_trace_viewer_url="https://jaeger.example.com/")
        assert s.otel_trace_viewer_url == "https://jaeger.example.com/"

    def test_accepts_empty_string(self) -> None:
        """Empty is the "not configured" default — must not
        trigger the scheme check."""
        from backend.config import Settings

        s = Settings(otel_trace_viewer_url="")
        assert s.otel_trace_viewer_url == ""

    def test_rejects_missing_host(self) -> None:
        """``https:///path`` has a scheme but no host — still a
        broken URL that an admin UI shouldn't dereference."""
        import pydantic
        import pytest as _pt

        from backend.config import Settings

        with _pt.raises(pydantic.ValidationError):
            Settings(otel_trace_viewer_url="https:///")
