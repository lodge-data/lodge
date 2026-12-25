"""Unit tests for connector dispatch + URL safety.

The dispatch helper now delegates to the source's own
`categorize_error` when one was successfully constructed; the
per-source taxonomy lives in `test_error_taxonomy.py`. The tests
here cover only the source-less fallback branch — the path the
worker hits for errors that occurred before source construction
(decryption failures, registry lookup misses, etc.).
"""

from __future__ import annotations

import pytest

from backend.core.connectors.jobs.dispatch import categorize_connector_error
from backend.core.connectors.sources.errors import ConnectorErrorKind
from backend.core.llm.providers import is_safe_provider_url

pytestmark = pytest.mark.unit


class TestCategorizeConnectorErrorFallback:
    """The source=None branch — only Fernet + the generic OS error
    family are recognized; everything else is `unknown`/transient.
    """

    def test_network_error(self):
        error = categorize_connector_error(ConnectionError("boom"))
        assert error.kind == ConnectorErrorKind.NETWORK.value
        assert error.is_terminal is False

    def test_timeout(self):
        error = categorize_connector_error(TimeoutError("slow"))
        assert error.kind == ConnectorErrorKind.NETWORK.value
        assert error.is_terminal is False

    def test_os_error(self):
        error = categorize_connector_error(OSError("disk full"))
        assert error.kind == ConnectorErrorKind.NETWORK.value
        assert error.is_terminal is False

    def test_unknown(self):
        error = categorize_connector_error(RuntimeError("something"))
        assert error.kind == ConnectorErrorKind.UNKNOWN.value
        assert error.is_terminal is False

    def test_invalid_fernet_token_is_terminal(self):
        pytest.importorskip("cryptography")
        from cryptography.fernet import InvalidToken

        error = categorize_connector_error(InvalidToken())
        assert error.kind == ConnectorErrorKind.CREDENTIALS_CORRUPTED.value
        assert error.is_terminal is True


class TestIsSafeProviderUrl:
    """Regression tests for the SSRF guard that a security review
    flagged as HIGH priority on GCE (metadata service exposure)."""

    def test_known_provider_published_host_ok(self):
        ok, reason = is_safe_provider_url("openai", "https://api.openai.com/v1")
        assert ok, reason

    def test_known_provider_wrong_host_rejected(self):
        ok, reason = is_safe_provider_url("openai", "https://evil.example.com/v1")
        assert not ok
        assert "allowlist" in reason.lower()

    def test_azure_openai_resource_host_ok(self):
        ok, reason = is_safe_provider_url(
            "azure_openai", "https://example-prod.openai.azure.com/openai/v1"
        )
        assert ok, reason

    def test_azure_openai_lookalike_host_rejected(self):
        # A host that merely contains the domain text is not under it.
        ok, reason = is_safe_provider_url(
            "azure_openai", "https://lodge.openai.azure.com.evil.example/openai/v1"
        )
        assert not ok
        assert "allowlist" in reason.lower()

    def test_azure_openai_requires_https(self):
        ok, reason = is_safe_provider_url("azure_openai", "http://lodge.openai.azure.com/openai/v1")
        assert not ok
        assert "https" in reason.lower()

    def test_minimax_host_ok(self):
        ok, reason = is_safe_provider_url("minimax", "https://api.minimaxi.chat/v1")
        assert ok, reason

    def test_google_ai_studio_host_ok(self):
        ok, reason = is_safe_provider_url(
            "google_ai_studio",
            "https://generativelanguage.googleapis.com/v1beta/openai",
        )
        assert ok, reason

    def test_google_ai_studio_wrong_host_rejected(self):
        ok, reason = is_safe_provider_url(
            "google_ai_studio",
            "https://generativelanguage.evil.example/v1beta/openai",
        )
        assert not ok
        assert "allowlist" in reason.lower()

    def test_openrouter_host_ok(self):
        ok, reason = is_safe_provider_url("openrouter", "https://openrouter.ai/api/v1")
        assert ok, reason

    def test_custom_http_rejected(self):
        ok, reason = is_safe_provider_url("custom", "http://api.example.com/v1")
        assert not ok
        assert "https" in reason.lower()

    def test_custom_metadata_hostname_rejected(self):
        ok, reason = is_safe_provider_url(
            "custom", "https://metadata.google.internal/computeMetadata/v1"
        )
        assert not ok
        assert "metadata" in reason.lower()

    def test_custom_localhost_rejected(self):
        # Even https — localhost still resolves to 127.0.0.1 which is rejected.
        ok, reason = is_safe_provider_url("custom", "https://localhost:9999/v1")
        assert not ok

    def test_empty_url_rejected(self):
        ok, reason = is_safe_provider_url("openai", "")
        assert not ok
        assert "empty" in reason.lower()

    def test_unknown_scheme_rejected(self):
        ok, reason = is_safe_provider_url("custom", "ftp://api.example.com/v1")
        assert not ok
        assert "scheme" in reason.lower()

    def test_unknown_provider_name_treated_as_custom(self):
        # Providers we don't know about fall through to the "custom" rules:
        # must be https, must resolve to a public IP.
        ok, reason = is_safe_provider_url("nonexistent", "https://api.openai.com/v1")
        # api.openai.com is public so this passes the strict path.
        assert ok, reason
