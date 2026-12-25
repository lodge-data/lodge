"""FRED connector connection-check unit tests."""

from __future__ import annotations

import httpx
import pytest

from backend.core.connectors.sources.fred import FREDSource
from backend.tests.unit.pipelines.fred_connector_test_helpers import (
    _config,
    _metadata,
    _patch_clients,
    _routing_handler,
)

pytestmark = pytest.mark.unit


def test_check_connection_succeeds_with_valid_series_metadata(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_clients(monkeypatch, _routing_handler({"/fred/series": _metadata()}))

    source = FREDSource(credentials={"api_key": "demo"}, config=_config())
    ok, reason = source.check_connection()

    assert ok is True
    assert reason is None


def test_check_connection_reports_invalid_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(403, content=b'{"error":"bad key"}')

    _patch_clients(monkeypatch, handler)
    source = FREDSource(credentials={"api_key": "wrong"}, config=_config())
    ok, reason = source.check_connection()

    assert ok is False
    assert reason is not None and "API key" in reason


def test_check_connection_reports_unknown_series_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(400, content=b'{"error_message": "Bad Request"}')

    _patch_clients(monkeypatch, handler)
    source = FREDSource(credentials={"api_key": "demo"}, config={"series_ids": ["NOTAREAL"]})
    ok, reason = source.check_connection()

    assert ok is False
    assert reason is not None and "NOTAREAL" in reason


def test_check_connection_handles_rate_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(429, content=b"")

    _patch_clients(monkeypatch, handler)
    source = FREDSource(credentials={"api_key": "demo"}, config=_config())
    ok, reason = source.check_connection()

    assert ok is False
    assert reason is not None and "rate-limited" in reason


def test_check_connection_handles_network_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("dns failed")

    _patch_clients(monkeypatch, handler)
    source = FREDSource(credentials={"api_key": "demo"}, config=_config())
    ok, reason = source.check_connection()

    assert ok is False
    assert reason is not None
