"""Connection-check tests for the Hacker News connector."""

from __future__ import annotations

import httpx
import pytest

from backend.core.connectors.sources.hackernews import HackerNewsSource
from backend.tests.unit.pipelines.hackernews_connector_test_helpers import patch_clients

pytestmark = pytest.mark.unit

# -----------------------------------------------------------------------------
# check_connection
# -----------------------------------------------------------------------------


def test_check_connection_succeeds_when_maxitem_returns_integer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"42345678")

    patch_clients(monkeypatch, handler)
    source = HackerNewsSource(credentials={}, config={})
    ok, reason = source.check_connection()

    assert ok is True
    assert reason is None


def test_check_connection_fails_on_non_integer_body(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b'"not an int"')

    patch_clients(monkeypatch, handler)
    source = HackerNewsSource(credentials={}, config={})
    ok, reason = source.check_connection()

    assert ok is False
    assert reason is not None and "expected an integer" in reason


def test_check_connection_fails_on_non_json_body(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"<html>nope</html>")

    patch_clients(monkeypatch, handler)
    source = HackerNewsSource(credentials={}, config={})
    ok, reason = source.check_connection()

    assert ok is False
    assert reason is not None and "non-JSON" in reason


@pytest.mark.parametrize(
    ("status", "match"),
    [(429, "rate-limited"), (500, "HTTP 500"), (503, "HTTP 503")],
)
def test_check_connection_reports_http_failures(
    monkeypatch: pytest.MonkeyPatch,
    status: int,
    match: str,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, content=b"")

    patch_clients(monkeypatch, handler)
    source = HackerNewsSource(credentials={}, config={})
    ok, reason = source.check_connection()

    assert ok is False
    assert reason is not None and match in reason


def test_check_connection_handles_network_error(monkeypatch: pytest.MonkeyPatch) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("dns lookup failed")

    patch_clients(monkeypatch, handler)
    source = HackerNewsSource(credentials={}, config={})
    ok, reason = source.check_connection()

    assert ok is False
    assert reason is not None
