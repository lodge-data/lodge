"""Unit tests for the Gmail connector.

Exercises spec/check/discover/read against a mocked Gmail HTTP API.
The connector uses Lodge's native HTTP JSON helper, so the tests
prove pagination, auth, and error handling without making real
Gmail API calls.
"""

from __future__ import annotations

import asyncio

import pytest
import responses
from responses import matchers

from backend.core.connectors.sources import SourceRegistry
from backend.core.connectors.sources.errors import ConnectorErrorKind
from backend.core.connectors.sources.gmail import GmailSource
from backend.tests.unit.operations._gmail_connector_test_helpers import (
    DEFAULT_CONFIG,
    DEFAULT_CREDS,
    GMAIL_BASE,
    gmail_http_error,
    gmail_label,
    gmail_service_disabled_payload,
    gmail_thread,
)

pytestmark = pytest.mark.unit


# ----------------------------------------------------------------------
# Registry + spec
# ----------------------------------------------------------------------


def test_gmail_registers_with_registry() -> None:
    cls = SourceRegistry.get("gmail")
    assert cls is GmailSource


def test_gmail_spec_advertises_oauth_and_credentials() -> None:
    spec = GmailSource.spec()
    assert spec.connector_type == "gmail"
    assert spec.display_name == "Gmail"
    assert spec.supports_oauth is True
    assert spec.oauth_provider_key == "gmail"
    assert set(spec.config_schema["properties"]) == {
        "sync_scope",
        "query",
        "label_ids",
        "include_spam_trash",
        "max_threads",
    }
    assert spec.config_schema["properties"]["label_ids"]["items"]["type"] == "string"
    assert "default" not in spec.config_schema["properties"]["max_threads"]
    assert "maximum" not in spec.config_schema["properties"]["max_threads"]
    assert spec.credentials_schema["properties"]["refresh_token"]["x-lodge-secret"] is True
    assert spec.credentials_schema["properties"]["access_token"]["x-lodge-secret"] is True


# ----------------------------------------------------------------------
# check_connection — hits GET /users/me/labels
# ----------------------------------------------------------------------


@responses.activate
def test_check_connection_succeeds_with_valid_token() -> None:
    responses.add(
        responses.GET,
        f"{GMAIL_BASE}/labels",
        json={
            "labels": [gmail_label("INBOX", "INBOX", label_type="system")],
        },
        match=[
            matchers.header_matcher({"Authorization": "Bearer sentinel-test-token-not-a-secret"})
        ],
        status=200,
    )

    source = GmailSource(credentials=DEFAULT_CREDS, config=DEFAULT_CONFIG)
    ok, reason = source.check_connection()
    assert ok is True
    assert reason is None


@responses.activate
def test_check_connection_refreshes_oauth_refresh_token(monkeypatch: pytest.MonkeyPatch) -> None:
    def _fake_refresh(spec, refresh_token, **_kwargs):
        assert spec.key == "gmail"
        assert refresh_token == "stored-refresh"
        return {"access_token": "fresh-access"}

    monkeypatch.setattr(
        "backend.core.connectors.oauth.flow.refresh_access_token",
        _fake_refresh,
    )
    responses.add(
        responses.GET,
        f"{GMAIL_BASE}/labels",
        json={"labels": [gmail_label("INBOX", "INBOX", label_type="system")]},
        match=[matchers.header_matcher({"Authorization": "Bearer fresh-access"})],
        status=200,
    )

    source = GmailSource(credentials={"refresh_token": "stored-refresh"}, config=DEFAULT_CONFIG)
    ok, reason = source.check_connection()
    assert ok is True
    assert reason is None


@responses.activate
def test_check_connection_fails_on_401_with_terminal_error() -> None:
    responses.add(
        responses.GET,
        f"{GMAIL_BASE}/labels",
        json={"error": {"code": 401, "message": "Invalid Credentials"}},
        status=401,
    )

    source = GmailSource(credentials={"access_token": "bad"}, config=DEFAULT_CONFIG)
    ok, reason = source.check_connection()
    assert ok is False
    assert reason is not None


@responses.activate
def test_check_connection_fails_on_403_for_missing_scope() -> None:
    responses.add(
        responses.GET,
        f"{GMAIL_BASE}/labels",
        json={
            "error": {
                "code": 403,
                "message": "Request had insufficient authentication scopes.",
            }
        },
        status=403,
    )

    source = GmailSource(credentials=DEFAULT_CREDS, config=DEFAULT_CONFIG)
    ok, reason = source.check_connection()
    assert ok is False
    assert reason is not None
    assert "gmail.readonly" in reason


@responses.activate
def test_check_connection_explains_disabled_gmail_api() -> None:
    responses.add(
        responses.GET,
        f"{GMAIL_BASE}/labels",
        json=gmail_service_disabled_payload(),
        status=403,
    )

    source = GmailSource(credentials=DEFAULT_CREDS, config=DEFAULT_CONFIG)
    ok, reason = source.check_connection()
    assert ok is False
    assert reason is not None
    assert "Gmail API is disabled" in reason
    assert "687703290222" in reason
    assert "https://console.developers.google.com/apis/api/gmail.googleapis.com" in reason


# ----------------------------------------------------------------------
# discover — sync stream (threads)
# ----------------------------------------------------------------------


def test_discover_returns_thread_stream() -> None:
    source = GmailSource(credentials=DEFAULT_CREDS, config=DEFAULT_CONFIG)
    streams = source.streams()
    names = sorted(s.name for s in streams)
    assert names == ["threads"]


# ----------------------------------------------------------------------
# Error mapping — categorize_error inherits from the adapter
# ----------------------------------------------------------------------


def test_categorize_unknown_error_maps_to_unknown_kind() -> None:
    err = GmailSource.categorize_error(ValueError("totally unrelated"))
    assert err.kind == ConnectorErrorKind.UNKNOWN.value
    assert err.is_terminal is False


def test_categorize_network_error_classified_as_network() -> None:
    err = GmailSource.categorize_error(ConnectionError("upstream down"))
    assert err.kind == ConnectorErrorKind.NETWORK.value


def test_categorize_refresh_error_is_auth_revoked() -> None:
    from backend.core.connectors.sources.gmail import GmailAuthError

    err = GmailSource.categorize_error(GmailAuthError("refresh failed"))
    assert err.kind == ConnectorErrorKind.AUTH_REVOKED.value


def test_categorize_disabled_gmail_api_is_actionable_config_error() -> None:
    err = GmailSource.categorize_error(gmail_http_error(403, gmail_service_disabled_payload()))
    assert err.kind == ConnectorErrorKind.CONFIG_INVALID.value
    assert err.is_terminal is True
    assert err.message is not None
    assert "Gmail API is disabled" in err.message
    assert "687703290222" in err.message
    assert "overview?project=687703290222" in err.message


def test_categorize_insufficient_scope_is_auth_revoked() -> None:
    err = GmailSource.categorize_error(
        gmail_http_error(
            403,
            {
                "error": {
                    "code": 403,
                    "message": "Request had insufficient authentication scopes.",
                    "status": "PERMISSION_DENIED",
                    "details": [
                        {
                            "@type": "type.googleapis.com/google.rpc.ErrorInfo",
                            "reason": "ACCESS_TOKEN_SCOPE_INSUFFICIENT",
                        }
                    ],
                }
            },
        )
    )
    assert err.kind == ConnectorErrorKind.AUTH_REVOKED.value
    assert err.message is not None
    assert "gmail.readonly" in err.message


def test_categorize_bad_gmail_query_is_config_error() -> None:
    err = GmailSource.categorize_error(
        gmail_http_error(
            400,
            {
                "error": {
                    "code": 400,
                    "message": "Invalid query",
                    "status": "INVALID_ARGUMENT",
                }
            },
        )
    )
    assert err.kind == ConnectorErrorKind.CONFIG_INVALID.value
    assert err.message == "Invalid query"


@responses.activate
def test_preview_sync_samples_configured_gmail_threads() -> None:
    responses.add(
        responses.GET,
        f"{GMAIL_BASE}/labels",
        json={"labels": [gmail_label("INBOX", "INBOX", label_type="system")]},
        status=200,
    )
    responses.add(
        responses.GET,
        f"{GMAIL_BASE}/threads",
        match=[matchers.query_param_matcher({"maxResults": "10", "q": "newer_than:7d"})],
        json={
            "threads": [
                gmail_thread("thread-1", "Welcome"),
                gmail_thread("thread-2", "Quarterly review"),
            ],
            "resultSizeEstimate": 12,
        },
        status=200,
    )

    source = GmailSource(
        credentials=DEFAULT_CREDS,
        config={"query": "newer_than:7d", "max_threads": 10},
    )
    preview = asyncio.run(
        source.preview_sync(session_factory=lambda: None, connector=None, streams=source.streams())
    )
    assert preview["status"] == "record_preview"
    assert preview["connector_type"] == "gmail"
    assert preview["totals"]["records_found"] == 12
    assert preview["totals"]["records_to_process"] == 10
    assert preview["totals"]["records_to_skip"] == 2
    assert preview["totals"]["labels_found"] == 1
    assert [record["id"] for record in preview["records"]] == ["thread-1", "thread-2"]
