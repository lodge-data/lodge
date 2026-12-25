"""FRED connector stream iteration unit tests."""

from __future__ import annotations

import json

import httpx
import pytest

from backend.core.connectors.sources.base import SyncMode
from backend.core.connectors.sources.fred import FREDConfigError, FREDSource
from backend.tests.unit.pipelines.fred_connector_test_helpers import (
    _async_collect,
    _metadata,
    _observations,
    _patch_clients,
    _routing_handler,
)

pytestmark = pytest.mark.unit


def test_stream_emits_one_row_per_observation(monkeypatch: pytest.MonkeyPatch) -> None:
    routes = {
        "/fred/series": _metadata(series_id="GDP"),
        "/fred/series/observations": _observations(
            points=[("2024-01-01", "27000.0"), ("2024-04-01", "27500.0")]
        ),
    }
    _patch_clients(monkeypatch, _routing_handler(routes))

    source = FREDSource(credentials={"api_key": "demo"}, config={"series_ids": ["GDP"]})
    stream = source.streams()[0]
    records = _async_collect(stream.read_records(SyncMode.INCREMENTAL, stream_state=None))

    assert len(records) == 2
    assert [r.data["date"] for r in records] == ["2024-01-01", "2024-04-01"]
    assert all(r.data["series_id"] == "GDP" for r in records)
    assert records[0].data["value"] == pytest.approx(27000.0)


def test_stream_skips_observations_at_or_before_prior_cursor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    routes = {
        "/fred/series": _metadata(),
        "/fred/series/observations": _observations(
            points=[
                ("2024-01-01", "27000.0"),
                ("2024-04-01", "27500.0"),
                ("2024-07-01", "28000.0"),
            ]
        ),
    }
    _patch_clients(monkeypatch, _routing_handler(routes))

    source = FREDSource(credentials={"api_key": "demo"}, config={"series_ids": ["GDP"]})
    stream = source.streams()[0]
    state = {"last_date": "2024-04-01"}
    records = _async_collect(stream.read_records(SyncMode.INCREMENTAL, stream_state=state))

    assert [r.data["date"] for r in records] == ["2024-07-01"]


def test_stream_propagates_value_dot_as_none(monkeypatch: pytest.MonkeyPatch) -> None:
    routes = {
        "/fred/series": _metadata(),
        "/fred/series/observations": _observations(
            points=[("2024-01-01", "27000.0"), ("2024-04-01", ".")]
        ),
    }
    _patch_clients(monkeypatch, _routing_handler(routes))

    source = FREDSource(credentials={"api_key": "demo"}, config={"series_ids": ["GDP"]})
    stream = source.streams()[0]
    records = _async_collect(stream.read_records(SyncMode.INCREMENTAL, stream_state=None))

    values = [r.data["value"] for r in records]
    assert values == [pytest.approx(27000.0), None]


def test_stream_raises_when_metadata_is_empty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    routes = {"/fred/series": {"seriess": []}}
    _patch_clients(monkeypatch, _routing_handler(routes))

    source = FREDSource(credentials={"api_key": "demo"}, config={"series_ids": ["GDP"]})
    stream = source.streams()[0]
    with pytest.raises(ValueError, match="unexpected metadata"):
        _async_collect(stream.read_records(SyncMode.INCREMENTAL, stream_state=None))


def test_stream_fails_when_the_only_series_does_not_exist(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            400,
            content=(
                b'{"error_code":400,"error_message":"Bad Request.  The series does not exist."}'
            ),
        )

    _patch_clients(monkeypatch, handler)
    source = FREDSource(credentials={"api_key": "demo"}, config={"series_ids": ["NOTAREAL"]})
    stream = source.streams()[0]
    with pytest.raises(FREDConfigError, match="NOTAREAL"):
        _async_collect(stream.read_records(SyncMode.INCREMENTAL, stream_state=None))


def test_get_updated_state_returns_latest_date_for_series(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    routes = {
        "/fred/series": _metadata(),
        "/fred/series/observations": _observations(
            points=[("2024-01-01", "27000"), ("2024-04-01", "27500")]
        ),
    }
    _patch_clients(monkeypatch, _routing_handler(routes))

    source = FREDSource(credentials={"api_key": "demo"}, config={"series_ids": ["GDP"]})
    stream = source.streams()[0]
    records = _async_collect(stream.read_records(SyncMode.INCREMENTAL, stream_state=None))

    new_state = stream.get_updated_state(None, records[-1].data)
    assert new_state == {"last_date": "2024-04-01"}


def test_first_sync_passes_observation_start_to_query(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When no prior cursor exists, the configured observation_start is
    forwarded as a query parameter so FRED does not return pre-window
    history."""

    captured: dict[str, str | None] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/fred/series":
            return httpx.Response(200, content=json.dumps(_metadata()).encode())
        captured["observation_start"] = request.url.params.get("observation_start")
        return httpx.Response(
            200,
            content=json.dumps(_observations(points=[("2020-01-01", "1.0")])).encode(),
        )

    _patch_clients(monkeypatch, handler)
    source = FREDSource(
        credentials={"api_key": "demo"},
        config={"series_ids": ["GDP"], "observation_start": "2020-01-01"},
    )
    stream = source.streams()[0]
    _async_collect(stream.read_records(SyncMode.INCREMENTAL, stream_state=None))

    assert captured["observation_start"] == "2020-01-01"


def test_second_sync_uses_cursor_not_config_observation_start(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Subsequent syncs prefer the per-series cursor over the
    config-level observation_start."""

    captured: dict[str, str | None] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/fred/series":
            return httpx.Response(200, content=json.dumps(_metadata()).encode())
        captured["observation_start"] = request.url.params.get("observation_start")
        return httpx.Response(200, content=json.dumps(_observations(points=[])).encode())

    _patch_clients(monkeypatch, handler)
    source = FREDSource(
        credentials={"api_key": "demo"},
        config={"series_ids": ["GDP"], "observation_start": "2000-01-01"},
    )
    stream = source.streams()[0]
    _async_collect(
        stream.read_records(SyncMode.INCREMENTAL, stream_state={"last_date": "2024-04-01"})
    )

    assert captured["observation_start"] == "2024-04-01"
