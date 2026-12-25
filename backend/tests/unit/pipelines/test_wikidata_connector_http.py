from __future__ import annotations

import json

import httpx
import pytest

from backend.core.connectors.sources import wikidata as wikidata_module
from backend.core.connectors.sources.wikidata import WikidataConfigError, WikidataSource
from backend.tests.unit.pipelines.wikidata_connector_helpers import (
    config,
    patch_clients,
    sparql_response,
)

pytestmark = pytest.mark.unit


def test_check_connection_succeeds_with_valid_response(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    response_body = sparql_response(variables=["item"], bindings=[])

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=json.dumps(response_body).encode())

    patch_clients(monkeypatch, handler)
    source = WikidataSource(credentials={}, config=config())
    ok, reason = source.check_connection()

    assert ok is True
    assert reason is None


def test_check_connection_reports_400_as_syntax_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(400, content=b"parse error")

    patch_clients(monkeypatch, handler)
    source = WikidataSource(credentials={}, config=config())
    ok, reason = source.check_connection()

    assert ok is False
    assert reason is not None and "syntax" in reason


def test_check_connection_reports_429(monkeypatch: pytest.MonkeyPatch) -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(429, content=b"")

    patch_clients(monkeypatch, handler)
    source = WikidataSource(credentials={}, config=config())
    ok, reason = source.check_connection()

    assert ok is False
    assert reason is not None and "rate-limited" in reason


def test_check_connection_rejects_response_without_vars(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=json.dumps({"head": {"vars": []}}).encode())

    patch_clients(monkeypatch, handler)
    source = WikidataSource(credentials={}, config=config())
    ok, reason = source.check_connection()

    assert ok is False
    assert reason is not None and "project" in reason


def _http_status_error(status: int) -> httpx.HTTPStatusError:
    request = httpx.Request("GET", wikidata_module._WIKIDATA_SPARQL_ENDPOINT)
    response = httpx.Response(status, request=request)
    return httpx.HTTPStatusError("boom", request=request, response=response)


def test_categorize_error_maps_config_error_to_config_invalid() -> None:
    error = WikidataSource.categorize_error(WikidataConfigError("bad query"))
    assert error.kind == "config_invalid"


def test_categorize_error_maps_400_to_config_invalid() -> None:
    """WDQS 400 means the operator's SPARQL failed to parse - they
    need to fix the query string."""

    error = WikidataSource.categorize_error(_http_status_error(400))
    assert error.kind == "config_invalid"


def test_categorize_error_maps_429_with_retry_after() -> None:
    request = httpx.Request("GET", wikidata_module._WIKIDATA_SPARQL_ENDPOINT)
    response = httpx.Response(429, headers={"Retry-After": "30"}, request=request)
    exc = httpx.HTTPStatusError("too many", request=request, response=response)

    error = WikidataSource.categorize_error(exc)
    assert error.kind == "rate_limited"
    assert error.retry_after == 30


def test_categorize_error_maps_5xx_to_upstream_5xx() -> None:
    error = WikidataSource.categorize_error(_http_status_error(503))
    assert error.kind == "upstream_5xx"


def test_categorize_error_maps_network_to_network() -> None:
    error = WikidataSource.categorize_error(httpx.ConnectError("dns"))
    assert error.kind == "network"
