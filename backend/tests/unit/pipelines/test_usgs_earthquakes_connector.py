"""Tests for the USGS earthquakes connector source.

Mirrors ``test_coingecko_connector.py`` for the error-classification
matrix, plus a structural test for the CSV record-parsing path
(USGS-specific) and the geometry derivation.
"""

from __future__ import annotations

import asyncio
from typing import Any

import httpx
import pytest

from backend.core.connectors.sources.registry import SourceRegistry
from backend.core.connectors.sources.usgs_earthquakes import (
    UsgsEarthquakesConfigError,
    UsgsEarthquakesSource,
    UsgsEarthquakesStream,
)

pytestmark = pytest.mark.unit


# --- config validation -----------------------------------------------------


def _config(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {"feed": "all_day"}
    base.update(overrides)
    return base


def test_usgs_default_feed_is_all_day() -> None:
    source = UsgsEarthquakesSource(credentials={}, config={})
    assert source._feed == "all_day"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("all_hour", "all_hour"),
        ("ALL_DAY", "all_day"),
        (" all_week ", "all_week"),
        ("all_month", "all_month"),
    ],
)
def test_usgs_normalizes_feed_name(raw: str, expected: str) -> None:
    source = UsgsEarthquakesSource(credentials={}, config=_config(feed=raw))
    assert source._feed == expected


@pytest.mark.parametrize("bad_feed", ["all_year", "weekly", 7, [], None, ""])
def test_usgs_rejects_unsupported_feed(bad_feed: object) -> None:
    if bad_feed is None:
        # ``None`` is special-cased to default; not a rejection.
        return
    with pytest.raises(UsgsEarthquakesConfigError, match="config.feed must be one of"):
        UsgsEarthquakesSource(credentials={}, config={"feed": bad_feed})


def test_usgs_predict_table_names_handles_invalid_config() -> None:
    # ``predict_table_names`` is called from operator-input paths
    # before validation runs; it should fail soft (None) rather than
    # crash. Mirrors the CoinGecko shape.
    assert UsgsEarthquakesSource.predict_table_names({"feed": "bogus"}) is None
    assert UsgsEarthquakesSource.predict_table_names({"feed": "all_day"}) == ["earthquakes_all_day"]


def test_usgs_registers_with_source_registry() -> None:
    # Side-effect import on the package __init__ should expose this
    # connector_type lookup. Mirrors how every connector is wired.
    cls = SourceRegistry.get("usgs_earthquakes")
    assert cls is UsgsEarthquakesSource


def test_usgs_default_entity_model_is_row_per_entity() -> None:
    # Each USGS event has a unique id and never repeats across the
    # feed, so the natural shape is one Entity per row -- not
    # time_series (which is for one logical entity with many
    # observations indexed by timestamp, e.g. CoinGecko prices).
    assert UsgsEarthquakesSource.DEFAULT_ENTITY_MODEL == "row_per_entity"


# --- error classification -------------------------------------------------


def _http_status_error(status: int, headers: dict[str, str] | None = None) -> httpx.HTTPStatusError:
    request = httpx.Request("GET", "https://earthquake.usgs.gov/test")
    response = httpx.Response(status, headers=headers or {}, request=request, text="boom")
    return httpx.HTTPStatusError("boom", request=request, response=response)


def test_usgs_classifies_rate_limit_with_retry_after() -> None:
    error = UsgsEarthquakesSource.categorize_error(
        _http_status_error(429, headers={"Retry-After": "60"})
    )
    assert error.kind == "rate_limited"
    assert error.retry_after == 60


def test_usgs_classifies_config_error_as_terminal() -> None:
    error = UsgsEarthquakesSource.categorize_error(UsgsEarthquakesConfigError("bad feed"))
    assert error.kind == "config_invalid"
    assert error.is_terminal is True


@pytest.mark.parametrize("status", [400, 404])
def test_usgs_classifies_400_404_as_config_invalid(status: int) -> None:
    # USGS returns 404 if the feed name in the URL doesn't exist --
    # that's an operator-fixable config issue (typo'd the enum or
    # we shipped a stale ``_SUPPORTED_FEEDS``).
    error = UsgsEarthquakesSource.categorize_error(_http_status_error(status))
    assert error.kind == "config_invalid"
    assert error.is_terminal is True


@pytest.mark.parametrize("status", [405, 409, 418])
def test_usgs_classifies_other_4xx_as_unknown(status: int) -> None:
    error = UsgsEarthquakesSource.categorize_error(_http_status_error(status))
    assert error.kind == "unknown"


def test_usgs_classifies_5xx_as_upstream_error() -> None:
    error = UsgsEarthquakesSource.categorize_error(_http_status_error(503))
    assert error.kind == "upstream_5xx"


def test_usgs_classifies_network_error() -> None:
    error = UsgsEarthquakesSource.categorize_error(
        httpx.ConnectError("dns failure", request=httpx.Request("GET", "https://x"))
    )
    assert error.kind == "network"


# --- CSV parsing + geometry derivation ------------------------------------


_SAMPLE_CSV = (
    "time,latitude,longitude,depth,mag,magType,nst,gap,dmin,rms,net,id,"
    "updated,place,type,horizontalError,depthError,magError,magNst,status,"
    "locationSource,magSource\n"
    "2026-05-08T12:00:00.000Z,40.7,-74.0,5.5,2.4,ml,12,123,0.05,0.5,nc,"
    "nc73000001,2026-05-08T13:00:00.000Z,Some place,earthquake,0.5,1.0,"
    "0.1,8,reviewed,nc,nc\n"
    "2026-05-08T11:30:00.000Z,35.0,139.7,33.0,4.8,mw,30,80,0.1,0.6,us,"
    "us6000abcd,2026-05-08T12:30:00.000Z,Pacific,earthquake,1.0,2.0,"
    "0.2,15,reviewed,us,us\n"
    # Row with empty optional numerics + missing place -- exercises
    # the empty-string -> None coercion.
    "2026-05-08T11:00:00.000Z,0.0,0.0,,,ml,,,,,nc,nc73000099,"
    "2026-05-08T12:00:00.000Z,,earthquake,,,,,reviewed,nc,nc\n"
    # Row with a blank id -- should be dropped (can't survive upsert).
    "2026-05-08T10:00:00.000Z,1.0,1.0,1.0,1.0,ml,,,,,nc,,2026-05-08T11:00:00.000Z,"
    "Skipped,earthquake,,,,,reviewed,nc,nc\n"
)


def _drain_records(stream: UsgsEarthquakesStream) -> list[dict[str, Any]]:
    """Helper: drain ``read_records`` synchronously by stuffing the
    HTTP response into the source's accumulator path. We monkeypatch
    ``httpx.AsyncClient`` at import-time to avoid hitting the real
    USGS feed in the unit suite."""

    async def runner() -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        async for rec in stream.read_records(sync_mode="full_refresh", stream_state=None):
            out.append(rec.data)
        return out

    return asyncio.run(runner())


def test_usgs_stream_parses_csv_and_derives_geometry(monkeypatch: pytest.MonkeyPatch) -> None:
    """Round-trip the sample CSV through ``read_records``: numeric
    columns coerced, blank cells -> None, empty ids dropped, derived
    ``geom_wkt`` and ``geom_geojson`` populated when lat/lon are
    valid floats.

    Mocks the network: stub ``httpx.AsyncClient`` so the test stays
    offline + deterministic. The base ``Source`` class doesn't accept
    a custom HTTP client, so monkeypatching the constructor is the
    smallest-surface approach.
    """
    source = UsgsEarthquakesSource(credentials={}, config=_config())
    stream = UsgsEarthquakesStream(source=source, feed="all_day")

    class _FakeResponse:
        text = _SAMPLE_CSV
        status_code = 200

        def raise_for_status(self) -> None:
            return None

    class _FakeClient:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass

        async def __aenter__(self) -> "_FakeClient":
            return self

        async def __aexit__(self, *args: Any) -> None:
            return None

        async def request(self, method: str, url: str, **_kwargs: Any) -> _FakeResponse:
            assert method == "GET"
            assert "all_day.csv" in url
            return _FakeResponse()

    monkeypatch.setattr(
        "backend.core.connectors.sources.usgs_earthquakes.stream.httpx.AsyncClient",
        _FakeClient,
    )

    rows = _drain_records(stream)

    # The blank-id row was dropped; three valid events remain.
    assert len(rows) == 3
    assert {row["id"] for row in rows} == {
        "nc73000001",
        "us6000abcd",
        "nc73000099",
    }

    # First row: numeric columns are floats, geometry derived.
    nyc = next(r for r in rows if r["id"] == "nc73000001")
    assert nyc["latitude"] == 40.7
    assert nyc["longitude"] == -74.0
    assert nyc["depth"] == 5.5
    assert nyc["mag"] == 2.4
    assert nyc["place"] == "Some place"
    assert nyc["geom_wkt"] == "POINT(-74.0 40.7)"
    assert nyc["geom_geojson"] == '{"type": "Point", "coordinates": [-74.0, 40.7]}'

    # Empty-numeric row: missing fields are None, place is None too.
    null_row = next(r for r in rows if r["id"] == "nc73000099")
    assert null_row["depth"] is None
    assert null_row["mag"] is None
    assert null_row["place"] is None
    # lat=0, lon=0 are valid floats -- geometry IS derived (Null
    # Island, but legitimate from a parser standpoint).
    assert null_row["geom_wkt"] == "POINT(0.0 0.0)"

    # Column names are snake_cased so DataTable accepts them on
    # register. CSV ships magType / horizontalError / depthError /
    # magError / magNst / locationSource / magSource camelCase; if
    # this regression fires every USGS sync fails with "Refusing to
    # register column with unsafe name: 'magType'" before any row
    # lands.
    assert "magType" not in nyc
    assert "horizontalError" not in nyc
    assert nyc["mag_type"] == "ml"
    assert nyc["horizontal_error"] == 0.5
    assert nyc["depth_error"] == 1.0
    assert nyc["mag_error"] == 0.1
    assert nyc["mag_nst"] == 8
    assert nyc["location_source"] == "nc"
    assert nyc["mag_source"] == "nc"


def test_normalize_column_name_handles_camel_and_snake() -> None:
    """The normalizer is a thin re.sub but easy to break (off-by-one
    on adjacent uppers, lossy on already-snake names). Pin the
    exact transformations so a future refactor doesn't silently
    regress USGS column registration."""
    from backend.core.connectors.sources.usgs_earthquakes import (
        _normalize_column_name,
    )

    assert _normalize_column_name("magType") == "mag_type"
    assert _normalize_column_name("horizontalError") == "horizontal_error"
    assert _normalize_column_name("magNst") == "mag_nst"
    assert _normalize_column_name("locationSource") == "location_source"
    # Already snake_case stays put (no double-underscore).
    assert _normalize_column_name("place") == "place"
    assert _normalize_column_name("geom_wkt") == "geom_wkt"
    # Empty string is a no-op.
    assert _normalize_column_name("") == ""


def test_usgs_stream_skips_geometry_when_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    source = UsgsEarthquakesSource(credentials={}, config=_config(include_derived_geometry=False))
    stream = UsgsEarthquakesStream(source=source, feed="all_day")

    class _FakeResponse:
        text = _SAMPLE_CSV
        status_code = 200

        def raise_for_status(self) -> None:
            return None

    class _FakeClient:
        async def __aenter__(self) -> "_FakeClient":
            return self

        async def __aexit__(self, *args: Any) -> None:
            return None

        async def request(self, method: str, url: str, **_kwargs: Any) -> _FakeResponse:
            assert method == "GET"
            assert "all_day.csv" in url
            return _FakeResponse()

    monkeypatch.setattr(
        "backend.core.connectors.sources.usgs_earthquakes.stream.httpx.AsyncClient",
        lambda *a, **kw: _FakeClient(),
    )

    rows = _drain_records(stream)
    assert all("geom_wkt" not in row for row in rows)
    assert all("geom_geojson" not in row for row in rows)


# --- spec ----------------------------------------------------------------


def test_usgs_spec_advertises_full_feed_set() -> None:
    spec = UsgsEarthquakesSource.spec()
    feed_enum = spec.config_schema["properties"]["feed"]["enum"]
    assert set(feed_enum) == {"all_hour", "all_day", "all_week", "all_month"}
    # Snapshot semantics -- no incremental support.
    assert spec.features["supports_incremental"] is False
    assert spec.features["supports_check_connection"] is True
