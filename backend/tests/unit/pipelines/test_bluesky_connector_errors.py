"""Tests for Bluesky connector error classification and stream metadata."""

from __future__ import annotations

import httpx
import pytest

from backend.core.connectors.sources import bluesky as bluesky_module
from backend.core.connectors.sources.bluesky import (
    BlueskyAuthorFeedStream,
    BlueskyConfigError,
    BlueskySource,
)

pytestmark = pytest.mark.unit


def http_status_error(status: int) -> httpx.HTTPStatusError:
    request = httpx.Request("GET", f"{bluesky_module._BSKY_BASE}/x")
    response = httpx.Response(status, request=request)
    return httpx.HTTPStatusError("boom", request=request, response=response)


def test_categorize_error_maps_config_error_to_config_invalid() -> None:
    error = BlueskySource.categorize_error(BlueskyConfigError("bad handle"))

    assert error.kind == "config_invalid"
    assert error.is_terminal is True


def test_categorize_error_maps_400_to_config_invalid() -> None:
    error = BlueskySource.categorize_error(http_status_error(400))

    assert error.kind == "config_invalid"


def test_categorize_error_maps_429_with_retry_after() -> None:
    request = httpx.Request("GET", f"{bluesky_module._BSKY_BASE}/x")
    response = httpx.Response(429, headers={"Retry-After": "30"}, request=request)
    exc = httpx.HTTPStatusError("too many", request=request, response=response)

    error = BlueskySource.categorize_error(exc)

    assert error.kind == "rate_limited"
    assert error.retry_after == 30


def test_categorize_error_maps_5xx_to_upstream_5xx() -> None:
    error = BlueskySource.categorize_error(http_status_error(503))

    assert error.kind == "upstream_5xx"


def test_categorize_error_maps_network_errors() -> None:
    error = BlueskySource.categorize_error(httpx.ConnectError("dns failed"))

    assert error.kind == "network"


def test_stream_class_declares_internal_state_and_no_documents() -> None:
    assert BlueskyAuthorFeedStream.state_mode == "internal"
    assert BlueskyAuthorFeedStream.emit_documents is False
    assert BlueskyAuthorFeedStream.cursor_field == "indexed_at"


def test_materialized_source_path_uses_output_table_name() -> None:
    source = BlueskySource(
        credentials={},
        config={"handles": ["bsky.app"], "output_table_name": "social_feed"},
    )
    stream = source.streams()[0]

    assert source.materialized_source_path(stream) == "bluesky:social_feed"
