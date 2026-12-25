"""Error-classification tests for the Hacker News connector."""

from __future__ import annotations

import httpx
import pytest

from backend.core.connectors.sources.hackernews import HackerNewsConfigError, HackerNewsSource
from backend.tests.unit.pipelines.hackernews_connector_test_helpers import http_status_error

pytestmark = pytest.mark.unit

# -----------------------------------------------------------------------------
# Error classification
# -----------------------------------------------------------------------------


def test_categorize_error_maps_config_error_to_config_invalid() -> None:
    error = HackerNewsSource.categorize_error(HackerNewsConfigError("bad streams"))

    assert error.kind == "config_invalid"
    assert error.is_terminal is True


def test_categorize_error_maps_429_with_retry_after_to_rate_limited() -> None:
    request = httpx.Request("GET", "https://hacker-news.firebaseio.com/v0/maxitem.json")
    response = httpx.Response(429, headers={"Retry-After": "30"}, request=request)
    exc = httpx.HTTPStatusError("too many", request=request, response=response)

    error = HackerNewsSource.categorize_error(exc)

    assert error.kind == "rate_limited"
    assert error.retry_after == 30


def test_categorize_error_maps_5xx_to_upstream_5xx() -> None:
    error = HackerNewsSource.categorize_error(http_status_error(503))

    assert error.kind == "upstream_5xx"
    assert error.is_terminal is False


def test_categorize_error_maps_network_to_network() -> None:
    error = HackerNewsSource.categorize_error(httpx.ConnectError("dns failed"))

    assert error.kind == "network"


def test_categorize_error_falls_back_to_unknown() -> None:
    error = HackerNewsSource.categorize_error(ValueError("something else"))

    assert error.kind == "unknown"
