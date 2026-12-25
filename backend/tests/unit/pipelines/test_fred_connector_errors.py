"""FRED connector error-classification unit tests."""

from __future__ import annotations

import httpx
import pytest

from backend.core.connectors.sources import fred as fred_module
from backend.core.connectors.sources.fred import FREDConfigError, FREDSeriesStream, FREDSource
from backend.tests.unit.pipelines.fred_connector_test_helpers import _http_status_error

pytestmark = pytest.mark.unit


def test_categorize_error_maps_config_error_to_config_invalid() -> None:
    error = FREDSource.categorize_error(FREDConfigError("bad config"))

    assert error.kind == "config_invalid"
    assert error.is_terminal is True


def test_categorize_error_maps_400_to_config_invalid() -> None:
    """FRED uses 400 for unknown series_id; mapping to config_invalid
    lets the operator fix the bad identifier."""

    error = FREDSource.categorize_error(_http_status_error(400))

    assert error.kind == "config_invalid"


@pytest.mark.parametrize("status", [401, 403])
def test_categorize_error_maps_auth_status_to_auth_revoked(status: int) -> None:
    error = FREDSource.categorize_error(_http_status_error(status))

    assert error.kind == "auth_revoked"


def test_categorize_error_maps_429_with_retry_after() -> None:
    request = httpx.Request("GET", f"{fred_module._FRED_BASE}/series")
    response = httpx.Response(429, headers={"Retry-After": "60"}, request=request)
    exc = httpx.HTTPStatusError("too many", request=request, response=response)

    error = FREDSource.categorize_error(exc)

    assert error.kind == "rate_limited"
    assert error.retry_after == 60


def test_categorize_error_maps_5xx_to_upstream_5xx() -> None:
    error = FREDSource.categorize_error(_http_status_error(503))

    assert error.kind == "upstream_5xx"


def test_categorize_error_maps_network_errors() -> None:
    error = FREDSource.categorize_error(httpx.ConnectError("dns failed"))

    assert error.kind == "network"


def test_stream_class_declares_internal_state_and_no_documents() -> None:
    assert FREDSeriesStream.state_mode == "internal"
    assert FREDSeriesStream.emit_documents is False
    assert FREDSeriesStream.cursor_field == "date"


def test_materialized_source_path_uses_output_table_name() -> None:
    source = FREDSource(
        credentials={"api_key": "demo"},
        config={"series_ids": ["GDP"], "output_table_name": "macro_trends"},
    )
    stream = source.streams()[0]

    assert source.materialized_source_path(stream) == "fred:macro_trends"
