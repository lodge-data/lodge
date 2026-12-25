"""The bbox grid is what makes the geographic window cache a cache.

Every distinct snapped box is a full window build: node selection, edge
selection, binary encode. So the grid has one job beyond correctness -- two
viewports a operator cannot tell apart must land on the same cell.

The quantum used to be a fixed 1e-4 degrees, which is scale-blind. A viewport's
span varies by 2^18 between a facility and a continent, so that quantum was a
sixth of a screen zoomed in and a 1758th of a PIXEL zoomed out: above street
level every pixel of a pan and every frame of a zoom-out minted a new key and
rebuilt the window from scratch, over a box that was getting bigger as it
zoomed out. Nothing tested it, because the only coverage compared two cities
far enough apart that any grid separates them -- a test of correctness that a
cache with a 0% hit rate passes.
"""

from __future__ import annotations

import pytest

from backend.core.network.projections.windows.space import (
    GEO_BBOX_CELLS_ACROSS,
    GEO_BBOX_QUANTUM_DEGREES,
    geo_bbox_cell_size,
    geo_bbox_token,
    quantize_geo_bbox,
)

pytestmark = pytest.mark.unit

_VIEWPORT_PX = 1600
# Facility, neighbourhood, metro, region, continent.
_ZOOMS = (17, 14, 11, 8, 5, 2)


def _span_at_zoom(zoom: int) -> float:
    """Longitude degrees a 1600px viewport spans, in web mercator."""

    return 360.0 * _VIEWPORT_PX / (512.0 * 2**zoom)


def _box(lon: float, span: float) -> tuple[float, float, float, float]:
    """A pane-shaped box whose left edge is ``lon``, kept inside the world."""

    lat_span = min(span / 2, 60.0)
    return (lon, 10.0, lon + span, 10.0 + lat_span)


def _keys_per_screen_of_pan(zoom: int) -> int:
    """Distinct cache keys a one-screen pan mints, stepping a pixel at a time.

    The period, not the phase: an arbitrary starting longitude can sit one
    pixel from a cell edge, so "steps until the key first changes" measures
    where the pan began rather than how often it re-keys.
    """

    span = _span_at_zoom(zoom)
    per_px = span / _VIEWPORT_PX
    start_lon = -span / 2
    return len(
        {
            geo_bbox_token(_box(start_lon + step * per_px, span))
            for step in range(_VIEWPORT_PX)
        }
    )


def test_panning_reuse_does_not_collapse_as_the_operator_zooms_out() -> None:
    """The property the fixed quantum failed, and the reason zooming out crawled.

    Reuse distance must be a property of the GESTURE, not of the zoom level. A
    fixed quantum gave ~19px at z17 and less than a hundredth of a pixel at z2,
    so the cache worked only at maximum zoom and the most expensive windows to
    build were the ones guaranteed to miss.
    """

    keys = {zoom: _keys_per_screen_of_pan(zoom) for zoom in _ZOOMS}

    # Both edges of the box cross cell boundaries independently, and the
    # power-of-two floor puts the span between 8 and 16 cells, so a screen of
    # pan crosses at most ~2x16 boundaries. The number that matters is the one
    # this replaced: at zoom 8 the fixed quantum minted a key per PIXEL, so the
    # same gesture cost 1600 window builds.
    for zoom, minted in keys.items():
        assert minted <= 4 * GEO_BBOX_CELLS_ACROSS + 2, (
            f"at zoom {zoom} a one-screen pan mints {minted} cache keys, so an "
            "ordinary gesture rebuilds the window from scratch that many times"
        )
    # Scale-invariant, not merely adequate: the same gesture costs the same at
    # every zoom, which is the property a fixed quantum cannot have. Compared
    # only across zooms whose viewport fits inside the world -- a continental
    # box is clamped at +-180 and +-90, so it re-keys less often for a reason
    # that has nothing to do with the grid.
    unclamped = {zoom: minted for zoom, minted in keys.items() if _span_at_zoom(zoom) < 180.0}
    assert len(unclamped) >= 4, "too few unclamped zooms to call it invariant"
    assert len(set(unclamped.values())) == 1, unclamped


def test_a_snapped_box_always_covers_what_was_asked_for() -> None:
    """Snapping outward is load-bearing.

    A box snapped inward would leave a hairline of the viewport unserved at
    every cell edge, which draws as a strip of missing entities that moves as
    the operator pans.
    """

    for zoom in _ZOOMS:
        span = _span_at_zoom(zoom)
        requested = _box(-span / 2 + 0.0321, span)
        min_x, min_y, max_x, max_y = quantize_geo_bbox(requested)
        assert min_x <= requested[0], zoom
        assert min_y <= requested[1], zoom
        assert max_x >= requested[2], zoom
        assert max_y >= requested[3], zoom


def test_the_snapped_box_is_not_widened_out_of_all_proportion() -> None:
    """Reuse is bought with area, so the price is bounded.

    Each axis snaps on its own cell because a pane is wide and short; forcing
    one square cell would widen the short axis by far more than the span it is
    quantizing. The bound here is what keeps "share an artifact" from becoming
    "serve the whole continent to a facility view".
    """

    for zoom in _ZOOMS:
        span = _span_at_zoom(zoom)
        requested = _box(-span / 2 + 0.0321, span)
        min_x, _min_y, max_x, _max_y = quantize_geo_bbox(requested)
        widened = (max_x - min_x) / span
        assert widened <= 1.0 + 4.0 / GEO_BBOX_CELLS_ACROSS, (zoom, widened)


def test_distant_viewports_never_share_an_artifact() -> None:
    """The correctness property the original coverage pinned, kept.

    Huntsville and Seattle: a viewport over one cannot contain the other, so a
    shared key would serve an analyst another region's entities.
    """

    huntsville = geo_bbox_token((-87.0, 34.0, -86.0, 35.5))
    seattle = geo_bbox_token((-123.0, 47.0, -122.0, 48.0))
    assert huntsville != seattle


def test_the_tightest_viewports_keep_the_metre_scale_floor() -> None:
    """The one range where the fixed quantum was doing its job.

    Below the floor a cell would be finer than the ~11m the projection is
    stored at, so the grid would be minting keys for boxes that cannot differ
    in what they contain.
    """

    assert geo_bbox_cell_size(0.0) >= GEO_BBOX_QUANTUM_DEGREES
    assert geo_bbox_cell_size(1e-9) >= GEO_BBOX_QUANTUM_DEGREES
    # A degenerate box still snaps to something non-empty and ordered.
    min_x, min_y, max_x, max_y = quantize_geo_bbox((-89.4, 43.07, -89.4, 43.07))
    assert max_x >= min_x and max_y >= min_y


def test_cells_nest_across_zoom_levels() -> None:
    """Power-of-two cells, so neighbouring zooms share edges.

    A grid that slid with the span would re-key on a one-percent zoom drift,
    and the coarser level an operator zooms back out to would never be the box
    they zoomed in from.
    """

    for zoom in _ZOOMS:
        cell = geo_bbox_cell_size(_span_at_zoom(zoom))
        ratio = cell / GEO_BBOX_QUANTUM_DEGREES
        assert cell > 0
        # Exactly representable as a power of two.
        assert cell == 2.0 ** round(__import__("math").log2(cell))
        assert ratio > 0


def test_a_wrapping_viewport_gets_the_same_reuse_as_any_other() -> None:
    """The antimeridian is a whole input class that fell through the floor.

    A wrapping box arrives as ``min_x > max_x`` (170 .. -170), so ``max_x -
    min_x`` is NEGATIVE and the ``max(span, floor)`` guard swallowed it and
    handed back the smallest cell. Every Pacific viewport therefore kept the
    old degenerate behaviour -- hundreds of window builds per gesture -- while
    reading as fixed, because the guard looks like a floor rather than a hole.
    """

    span = _span_at_zoom(11)
    per_px = span / _VIEWPORT_PX

    def wrapping(offset: float) -> tuple[float, float, float, float]:
        # Straddles +-180: left edge just west of the seam, right edge east.
        return (180.0 - span / 2 + offset, 10.0, -180.0 + span / 2 + offset, 10.0 + span / 2)

    keys = {geo_bbox_token(wrapping(step * per_px)) for step in range(_VIEWPORT_PX)}
    assert len(keys) <= 4 * GEO_BBOX_CELLS_ACROSS + 2, (
        f"a wrapping viewport mints {len(keys)} keys per screen of pan, so the "
        "antimeridian gets none of the grid's reuse"
    )


def _covers_longitude(box: tuple[float, float, float, float], lon: float) -> bool:
    min_x, _min_y, max_x, _max_y = box
    if min_x <= max_x:
        return min_x <= lon <= max_x
    return lon >= min_x or lon <= max_x


def test_snapping_never_turns_a_wrapping_box_into_a_sliver() -> None:
    """Wrapping has to survive the snap as COVERAGE, not as a flag.

    A box that wraps nearly the whole world (``0.00005 .. 0.00001``) can snap
    to two multiples of the same cell and come out not wrapping -- and a box
    that stopped wrapping is not a wider version of the request, it is the
    complement of it: 360 degrees served as a 0.0001-degree sliver, which draws
    as an empty map rather than an error. What must hold is that every
    longitude the request covered is still covered, which the full world
    satisfies and the sliver does not.
    """

    for requested in (
        (0.00005, -10.0, 0.00001, 10.0),
        (170.0, -10.0, -170.0, 10.0),
        (179.9999, -1.0, -179.9999, 1.0),
    ):
        snapped = quantize_geo_bbox(requested)
        probes = [
            requested[0],
            requested[2],
            179.99,
            -179.99,
            (requested[0] + 360.0 + requested[2]) / 2 % 360.0 - 180.0,
        ]
        for lon in probes:
            if not _covers_longitude(requested, lon):
                continue
            assert _covers_longitude(snapped, lon), (
                f"{requested} covered {lon} but snapped to {snapped}, which does not"
            )
