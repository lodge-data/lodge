"""Live-network integration test for the USGS earthquakes connector.

Hits real ``earthquake.usgs.gov`` and verifies the connector parses
USGS's actual response shape correctly. This is the live-network
verification the unit suite (which mocks ``httpx.AsyncClient``)
cannot give us -- USGS could ship a column rename or a malformed
row tomorrow and the unit tests would still pass.

Marked ``integration``: skipped by default in CI runs. Run locally
or in a dedicated integration job:

    pytest backend/tests/integration/pipelines/test_usgs_earthquakes_connector_live.py \\
        -m integration

Network dependency: the test will skip itself (rather than fail) if
USGS is unreachable, so a local network blip doesn't false-fail.
"""

from __future__ import annotations

import asyncio
import re
from typing import Any

import httpx
import pytest

from backend.core.connectors.sources.usgs_earthquakes import (
    UsgsEarthquakesSource,
    UsgsEarthquakesStream,
)

pytestmark = pytest.mark.integration

# UUID4 / USGS event-id pattern. USGS event ids look like ``nc73000001``,
# ``us6000abcd``, ``ak023ngc7p1c``, etc -- 2-4 char network prefix +
# alnum body. Match leniently; a regex is just a sanity floor.
_EVENT_ID_RE = re.compile(r"^[a-z]{2,5}[0-9a-z]+$")


def _drain(stream: UsgsEarthquakesStream) -> list[dict[str, Any]]:
    async def runner() -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        async for rec in stream.read_records(sync_mode="full_refresh", stream_state=None):
            out.append(rec.data)
        return out

    return asyncio.run(runner())


def _network_or_skip(exc: Exception) -> None:
    """USGS reachability -- if the host is down or we have no internet,
    SKIP rather than fail. The test verifies our parser against real
    upstream data; an unreachable upstream is an environmental issue,
    not a regression. ``httpx.TransportError`` is the umbrella that
    covers ``NetworkError`` / ``TimeoutException`` / ``ProtocolError``
    plus their subclasses (``ConnectError``, ``ReadError``,
    ``WriteError``) without missing any transport-layer failure."""
    if isinstance(exc, httpx.TransportError):
        pytest.skip(f"USGS unreachable: {exc}")
    raise exc


def test_check_connection_live() -> None:
    """Real ping to USGS -- proves ``check_connection`` correctly
    reaches an HTTP 200 against a live feed. The all_hour feed is
    the smallest, so it loads fastest if the test runner is on a
    slow link."""
    source = UsgsEarthquakesSource(credentials={}, config={"feed": "all_hour"})
    try:
        ok, error = source.check_connection()
    except Exception as exc:
        _network_or_skip(exc)
        return
    assert ok is True, f"check_connection returned error: {error}"
    assert error is None


def test_real_feed_round_trip() -> None:
    """Hit the real ``all_hour`` feed and validate every row's
    structural shape + derived geometry. The hour feed almost
    always has at least one event; this is the smallest fixture
    that proves the parser handles real-world data."""
    source = UsgsEarthquakesSource(credentials={}, config={"feed": "all_hour"})
    stream = UsgsEarthquakesStream(source=source, feed="all_hour")
    try:
        rows = _drain(stream)
    except Exception as exc:
        _network_or_skip(exc)
        return

    # USGS has events almost continuously globally, but the hour
    # feed CAN be empty in rare quiet windows. Don't fail on empty
    # -- skip with an explanatory message so the operator knows
    # the run was inconclusive (vs. parser-broken).
    if not rows:
        pytest.skip(
            "USGS all_hour feed returned zero events -- skipping shape "
            "assertions. Re-run later or use all_day for a denser fixture."
        )

    for row in rows:
        # Every row must have an id that survived our parser's
        # blank-id drop; else we wouldn't have yielded it.
        assert isinstance(row["id"], str)
        assert _EVENT_ID_RE.match(row["id"]), f"unexpected id shape: {row['id']!r}"

        # Coordinates: USGS reports lat/lon as numerics. Empty cells
        # would have become None per our coercion rule.
        lat = row.get("latitude")
        lon = row.get("longitude")
        if lat is not None and lon is not None:
            assert isinstance(lat, float)
            assert isinstance(lon, float)
            assert -90.0 <= lat <= 90.0
            assert -180.0 <= lon <= 180.0
            # Derived geometry must be present + structurally
            # correct when lat/lon are valid floats.
            assert row["geom_wkt"] == f"POINT({lon} {lat})"
            assert row["geom_geojson"] == f'{{"type": "Point", "coordinates": [{lon}, {lat}]}}'

        # Timestamp: USGS emits ISO 8601 "...Z". We don't parse it
        # at the connector layer (storage as TEXT, the consumer
        # picks it up); just verify the column landed.
        assert isinstance(row["time"], str)
        assert row["time"].endswith("Z") or "+" in row["time"]

        # Magnitude + depth: optional numerics. When present, real
        # numbers (sane ranges).
        mag = row.get("mag")
        if mag is not None:
            assert isinstance(mag, float)
            assert -2.0 <= mag <= 12.0  # M-2 micro to theoretical max
        depth = row.get("depth")
        if depth is not None:
            assert isinstance(depth, float)
            # depth in km. USGS reports earth-surface events as 0;
            # deepest plausible (sub-mantle) is ~700.
            assert -10.0 <= depth <= 800.0


def test_real_feed_geometry_opt_out() -> None:
    """When ``include_derived_geometry=False`` the WKT and GeoJSON
    columns must NOT appear in any row. Mirrors the unit-test
    coverage but against real upstream data so we know the
    opt-out path doesn't regress when USGS adds columns."""
    source = UsgsEarthquakesSource(
        credentials={},
        config={"feed": "all_hour", "include_derived_geometry": False},
    )
    stream = UsgsEarthquakesStream(source=source, feed="all_hour")
    try:
        rows = _drain(stream)
    except Exception as exc:
        _network_or_skip(exc)
        return
    if not rows:
        pytest.skip("USGS all_hour feed empty")
    for row in rows:
        assert "geom_wkt" not in row
        assert "geom_geojson" not in row
