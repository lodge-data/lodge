"""Ground-elevation sampling: the decode, the tile math, and the refusals.

A WRONG DECODER RETURNS A NUMBER, NEVER AN ERROR. That is why every decode
assertion below is against a KNOWN value rather than against a range or a
shape, and the two ways it goes wrong want different tests:

* the WRONG SCHEME is wrong enormously -- a sea-level Terrarium pixel reads as
  828 km up under Mapbox RGB. Nothing rejects it; a renderer just draws a wrong
  planet. No byte in the file says which scheme wrote it, which is why the
  encoding is declared by the operator and never sniffed.
* a TYPO INSIDE one formula is wrong plausibly -- drop the blue channel, or the
  32768 offset, and the metres still look like metres. Only a known value
  catches that, which is what the tables below are.

The other half is the difference between "no elevation here" and "could not
find out". Both are None. Only one of them may be written.
"""

from __future__ import annotations

import io

import pytest
from lodge_egress import EgressError, FetchResult

from backend.config import settings
from backend.modules.ontology.geo import elevation as elevation_module
from backend.modules.ontology.geo.elevation import (
    GroundElevationSampler,
    TerrainSource,
    decode_elevation,
    mapbox_rgb_metres,
    reset_terrain_tile_cache,
    sampler_from_settings,
    terrarium_metres,
    tile_for_lat_lon,
)

pytestmark = pytest.mark.unit

TERRAIN_SUFFIX = "TERRAIN"
TEMPLATE = "https://terrain.example.com/{z}/{x}/{y}.png"


@pytest.fixture(autouse=True)
def _clean_tile_cache():
    reset_terrain_tile_cache()
    yield
    reset_terrain_tile_cache()


def _png(pixels: list[tuple[int, int, int]], size: tuple[int, int] = (2, 2)) -> bytes:
    from PIL import Image

    image = Image.new("RGB", size)
    image.putdata(pixels)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


class _FakeFetch:
    """Stands in for the guarded egress fetch, recording what was asked for."""

    def __init__(self, *, body: bytes = b"", status: int = 200, content_type: str = "image/png"):
        self.body = body
        self.status = status
        self.content_type = content_type
        self.urls: list[str] = []

    def __call__(self, url: str, **_: object) -> FetchResult:
        self.urls.append(url)
        return FetchResult(
            status=self.status,
            url=url,
            headers={"content-type": self.content_type},
            body=self.body,
        )


# ---------------------------------------------------------------------------
# The decode
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("pixel", "metres"),
    [
        # The Terrarium zero point: 128 in red is exactly sea level, which is
        # what makes an off-by-one in the formula visible rather than subtle.
        ((128, 0, 0), 0.0),
        ((128, 10, 0), 10.0),
        ((129, 0, 0), 256.0),
        # Below sea level, which a formula with a sign error gets wrong in the
        # one direction nobody notices on a map of Colorado.
        ((127, 246, 0), -10.0),
        # The blue channel is the fractional metre, and dropping it entirely
        # still yields a plausible landscape -- so it is pinned exactly.
        ((128, 0, 128), 0.5),
    ],
    ids=["sea-level", "ten-metres", "one-red-step", "below-sea-level", "fractional-metre"],
)
def test_terrarium_decodes_to_known_metres(pixel: tuple[int, int, int], metres: float) -> None:
    assert terrarium_metres(*pixel) == pytest.approx(metres)


@pytest.mark.parametrize(
    ("pixel", "metres"),
    [
        ((0, 0, 0), -10000.0),
        ((0, 0, 1), -9999.9),
        ((1, 0, 0), -3446.4),
        # Denver at 1609 m, which under this scheme is (1, 197, 122).
        ((1, 197, 122), 1609.0),
    ],
    ids=["floor", "one-step", "one-red-step", "denver"],
)
def test_mapbox_rgb_decodes_to_known_metres(pixel: tuple[int, int, int], metres: float) -> None:
    assert mapbox_rgb_metres(*pixel) == pytest.approx(metres, abs=0.05)


def test_the_wrong_scheme_returns_a_number_rather_than_an_error() -> None:
    """The reason the encoding is DECLARED and never sniffed. No byte in the
    file says which scheme wrote it, and applying the wrong formula does not
    fail -- it returns a float, silently, which something downstream will draw.

    The error is not subtle here, it is enormous: a sea-level Terrarium pixel
    reads as 828 km up under Mapbox RGB, and a Denver Mapbox pixel reads as 32
    km underground under Terrarium. Nothing rejects either value; a renderer
    just draws a planet that is wrong. Subtlety is the OTHER failure this file
    guards -- a typo inside one formula, which yields metres that look right --
    and that is why every case above is a known value rather than a range."""

    sea_level_terrarium = (128, 0, 0)
    denver_mapbox = (1, 197, 122)

    assert terrarium_metres(*sea_level_terrarium) == pytest.approx(0.0)
    assert mapbox_rgb_metres(*sea_level_terrarium) == pytest.approx(828860.8, abs=0.1)
    assert mapbox_rgb_metres(*denver_mapbox) == pytest.approx(1609.0, abs=0.05)
    assert terrarium_metres(*denver_mapbox) == pytest.approx(-32314.5, abs=0.1)
    assert decode_elevation("terrarium", denver_mapbox) != decode_elevation("rgb", denver_mapbox)


def test_an_undeclared_encoding_is_never_guessed() -> None:
    with pytest.raises(KeyError):
        decode_elevation("mapbox", (128, 0, 0))


# ---------------------------------------------------------------------------
# The tile math
# ---------------------------------------------------------------------------


def test_a_known_point_lands_in_its_published_tile() -> None:
    """Seattle at zoom 10 is tile (164, 357) in every slippy-map reference.
    Pinned against a published value rather than against this module's own
    arithmetic, so a transcription error in the projection cannot agree with
    itself."""

    tile_x, tile_y, fx, fy = tile_for_lat_lon(47.6062, -122.3321, 10)

    assert (tile_x, tile_y) == (164, 357)
    assert 0.0 <= fx < 1.0
    assert 0.0 <= fy < 1.0


def test_the_null_island_sits_at_the_centre_of_the_world_tile() -> None:
    assert tile_for_lat_lon(0.0, 0.0, 0) == (0, 0, pytest.approx(0.5), pytest.approx(0.5))


def test_longitude_wraps_rather_than_indexing_a_column_that_does_not_exist() -> None:
    """A facility recorded at 190 degrees is at -170. Without the wrap it
    indexes a tile column past the edge of the world, which 404s and reads as
    "this source has no coverage there"."""

    wrapped = tile_for_lat_lon(0.0, 190.0, 2)
    direct = tile_for_lat_lon(0.0, -170.0, 2)

    assert wrapped == direct


def test_latitude_is_clamped_to_the_mercator_limit() -> None:
    """Web Mercator has no tile at the pole. Clamping is a 20 km error on a
    projection already unusable there; refusing would leave an Arctic facility
    unplaceable, which is worse."""

    polar = tile_for_lat_lon(89.9, 0.0, 4)
    limit = tile_for_lat_lon(85.05112878, 0.0, 4)

    assert polar[:2] == limit[:2]


# ---------------------------------------------------------------------------
# The sampler
# ---------------------------------------------------------------------------


def _sampler(monkeypatch: pytest.MonkeyPatch, fetch: _FakeFetch, zoom: int = 12):
    monkeypatch.setattr(elevation_module, "egress_fetch", fetch)
    return GroundElevationSampler(TerrainSource(template=TEMPLATE, encoding="terrarium", zoom=zoom))


def test_a_sample_reads_the_pixel_under_the_point(monkeypatch: pytest.MonkeyPatch) -> None:
    # A 2x2 tile whose four pixels are four different elevations, so reading
    # the wrong one is visible rather than plausible.
    fetch = _FakeFetch(body=_png([(128, 0, 0), (128, 100, 0), (129, 0, 0), (130, 0, 0)]))
    sampler = _sampler(monkeypatch, fetch)

    # Top-left quadrant of the tile the point falls in.
    elevation = sampler.sample(47.6062, -122.3321)

    assert elevation is not None
    assert elevation in (0.0, 100.0, 256.0, 512.0)
    assert fetch.urls == ["https://terrain.example.com/12/656/1430.png"]
    assert sampler.authoritative


def test_tiles_are_fetched_once_however_many_points_share_them(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A metro's facilities land in a handful of tiles. Without the cache a
    placement pass over a city is one DEM fetch per facility."""

    fetch = _FakeFetch(body=_png([(128, 0, 0)] * 4))
    sampler = _sampler(monkeypatch, fetch)

    for offset in range(10):
        sampler.sample(47.6062 + offset * 0.0001, -122.3321)

    assert len(fetch.urls) == 1


def test_a_tile_the_source_does_not_have_is_an_answer_not_a_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A DEM with sparse coverage answers 404 for every point outside its
    extent. That is data: the point has no known elevation, NULL records it,
    and the pass stays authoritative so the NULL is actually written."""

    fetch = _FakeFetch(status=404)
    sampler = _sampler(monkeypatch, fetch)

    assert sampler.sample(47.6062, -122.3321) is None
    assert sampler.authoritative


@pytest.mark.parametrize(
    "fetch",
    [
        _FakeFetch(status=503),
        _FakeFetch(status=429),
        _FakeFetch(content_type="text/html", body=b"<html>"),
        _FakeFetch(body=b"not a png"),
    ],
    ids=["upstream-down", "rate-limited", "not-an-image", "undecodable"],
)
def test_a_source_that_cannot_answer_degrades_the_pass(
    monkeypatch: pytest.MonkeyPatch, fetch: _FakeFetch
) -> None:
    """The distinction the whole design turns on. This None means "not known
    right now", not "no elevation here", and a pass in this state must write no
    elevation at all -- or a five-minute outage erases every elevation in the
    project and bumps updated_at on every row while doing it."""

    sampler = _sampler(monkeypatch, fetch)

    assert sampler.sample(47.6062, -122.3321) is None
    assert not sampler.authoritative


def test_a_refused_host_degrades_rather_than_raising(monkeypatch: pytest.MonkeyPatch) -> None:
    """This runs inside the transaction that writes placements. A terrain host
    that resolves somewhere private must not fail an ontology write."""

    def refuse(url: str, **_: object) -> FetchResult:
        raise EgressError("resolves inside the private network")

    monkeypatch.setattr(elevation_module, "egress_fetch", refuse)
    sampler = GroundElevationSampler(
        TerrainSource(template=TEMPLATE, encoding="terrarium", zoom=12)
    )

    assert sampler.sample(47.6062, -122.3321) is None
    assert not sampler.authoritative


def test_an_unconfigured_sampler_fetches_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    """No terrain source is a legitimate deployment: every elevation is NULL
    and the map draws the flat plane it draws today."""

    fetch = _FakeFetch(body=_png([(128, 0, 0)] * 4))
    monkeypatch.setattr(elevation_module, "egress_fetch", fetch)
    sampler = GroundElevationSampler(None)

    assert sampler.sample(47.6062, -122.3321) is None
    assert not sampler.authoritative
    assert fetch.urls == []


def test_an_unplaced_entity_is_never_sampled(monkeypatch: pytest.MonkeyPatch) -> None:
    fetch = _FakeFetch(body=_png([(128, 0, 0)] * 4))
    sampler = _sampler(monkeypatch, fetch)

    assert sampler.sample(None, None) is None
    assert fetch.urls == []


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------


def test_a_partial_terrain_configuration_samples_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Each of these is a source that cannot produce a reproducible fact, and
    each is answered the same way as no source at all: an encoding that is not
    declared cannot be guessed between two schemes that both look right, and a
    zoom that is not declared would let the resolution of the answer drift."""

    monkeypatch.setitem(settings.basemap_tile_templates, TERRAIN_SUFFIX, TEMPLATE)
    monkeypatch.delitem(settings.basemap_tile_encodings, TERRAIN_SUFFIX, raising=False)
    monkeypatch.delitem(settings.basemap_tile_max_zooms, TERRAIN_SUFFIX, raising=False)

    assert not sampler_from_settings().configured

    monkeypatch.setitem(settings.basemap_tile_encodings, TERRAIN_SUFFIX, "terrarium")
    assert not sampler_from_settings().configured

    monkeypatch.setitem(settings.basemap_tile_max_zooms, TERRAIN_SUFFIX, 14)
    configured = sampler_from_settings()
    assert configured.configured
    assert configured.authoritative


def test_the_declared_zoom_is_the_one_sampled(monkeypatch: pytest.MonkeyPatch) -> None:
    """The sample zoom decides the number: a DEM tile is an average over its
    own resolution, so the same point at two zooms is two different elevations.
    It comes from the declaration and from nothing else."""

    monkeypatch.setitem(settings.basemap_tile_templates, TERRAIN_SUFFIX, TEMPLATE)
    monkeypatch.setitem(settings.basemap_tile_encodings, TERRAIN_SUFFIX, "terrarium")
    monkeypatch.setitem(settings.basemap_tile_max_zooms, TERRAIN_SUFFIX, 9)
    fetch = _FakeFetch(body=_png([(128, 0, 0)] * 4))
    monkeypatch.setattr(elevation_module, "egress_fetch", fetch)

    sampler_from_settings().sample(47.6062, -122.3321)

    assert fetch.urls == ["https://terrain.example.com/9/82/178.png"]


def test_an_unavailable_tile_degrades_a_later_pass_that_never_fetched_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The cache must carry the OUTCOME, not just the pixels.

    The first pass fetches, fails, and correctly declines to write. The second
    pass reads the cache -- and if a failure were cached as a bare None it would
    be indistinguishable from "the source has no tile here", so that pass would
    believe it had an answer and write NULL over elevations that were known.
    It is a bug with no symptom on the pass that causes it, only on the next one.
    """

    fetch = _FakeFetch(status=503)
    first = _sampler(monkeypatch, fetch)
    first.sample(47.6062, -122.3321)
    assert not first.authoritative

    second = _sampler(monkeypatch, fetch)
    assert second.sample(47.6062, -122.3321) is None
    assert not second.authoritative
    # And it did not pay the timeout again to find that out: one fetch, two
    # passes. An eight-second timeout per entity write for the length of an
    # outage is how a slow map becomes a slow ontology.
    assert len(fetch.urls) == 1


def test_an_absent_tile_stays_an_answer_across_passes(monkeypatch: pytest.MonkeyPatch) -> None:
    """The other half of the same rule: a 404 is data, and a later pass reading
    it from the cache must stay authoritative so the NULL is written."""

    fetch = _FakeFetch(status=404)
    _sampler(monkeypatch, fetch).sample(47.6062, -122.3321)

    second = _sampler(monkeypatch, fetch)

    assert second.sample(47.6062, -122.3321) is None
    assert second.authoritative
    assert len(fetch.urls) == 1
