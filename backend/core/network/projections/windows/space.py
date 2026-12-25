"""The two coordinate spaces a persisted projection can be read in.

A projection row carries force-layout coordinates (``x``/``y``) and, for
entities whose type declares a geo binding, geographic coordinates
(``geo_x``/``geo_y``). They are the same rows read through different columns,
so every read path that can serve a map takes a ``space`` token instead of a
boolean, and the token travels all the way down to the SELECT list.

Cache identity is the reason the tokens are shaped the way they are. Warm
relational artifacts are addressed by string keys that live in a JSONB column
and in object storage; changing those strings orphans every warm artifact in
the fleet. So ``space_token`` returns the EMPTY string for the relational
space, and ``window_space_suffix`` returns the empty string for a relational
window: a projection-space key built through these helpers is byte-identical
to the key that shipped before geography existed.

Bounding boxes are quantized before they enter a cache key. An un-quantized
viewport produces a distinct artifact for every pixel of pan, and the window
metadata dict that holds them is read and rewritten on every graph GET. The
quantum is 1e-4 degrees (~11 m), which matches the client's geographic tile
floor, so a client that quantizes its own viewport lands on the same key.
"""

from __future__ import annotations

import math
from typing import Literal

Space = Literal["projection", "lnglat"]

SPACE_PROJECTION: Space = "projection"
SPACE_LNGLAT: Space = "lnglat"

GEO_LON_MIN = -180.0
GEO_LON_MAX = 180.0
GEO_LAT_MIN = -90.0
GEO_LAT_MAX = 90.0

# FLOOR for the cache-key quantum, in degrees. 1e-4 deg is ~11 m at the
# equator: fine enough that a facility-level viewport is not widened into its
# neighbours. This is the smallest cell, not the cell.
GEO_BBOX_QUANTUM_DEGREES = 1e-4

# Cells a viewport is snapped across, per axis. The quantum SCALES WITH THE
# VIEWPORT, which a fixed one cannot: a viewport's span varies by 2^18 between
# a facility and a continent, so 1e-4 degrees is a sixth of a screen when
# zoomed in and a 1758th of a pixel when zoomed out. Snapping in absolute
# degrees therefore cached nothing above street level -- every pixel of a pan
# and every frame of a zoom-out minted a new key, and each miss is a full
# window build (node selection, edge selection, binary encode) over a box that
# got bigger as it zoomed out. The two effects compound in the same direction,
# which is why zooming out was the slowest thing the pane did.
#
# Eight cells across means the box only re-snaps after a pan of an eighth of a
# screen, so a gesture reuses one artifact instead of minting hundreds, and a
# zoom level holds a bounded number of keys rather than an unbounded one.
GEO_BBOX_CELLS_ACROSS = 8

# Token used in place of a bounding box when a geographic read is unbounded.
_GEO_WORLD_BBOX_TOKEN = "world"


def coerce_space(value: str | None) -> Space | None:
    """Return the space named by ``value``, or None when it names nothing.

    Callers turn None into a 422. Returning None rather than falling back to
    the relational space is deliberate: silently serving force-layout
    coordinates to a client that asked for a map is the failure this whole
    module exists to prevent.
    """

    if value is None or value == "":
        return SPACE_PROJECTION
    if value == SPACE_PROJECTION:
        return SPACE_PROJECTION
    if value == SPACE_LNGLAT:
        return SPACE_LNGLAT
    return None


def space_token(space: Space) -> str:
    """Cache-key token for a space; EMPTY for the relational space.

    Empty on purpose. See the module docstring: relational keys must not move.
    """

    return "" if space == SPACE_PROJECTION else str(space)


def normalize_longitude(value: float) -> float:
    """Wrap a longitude into [-180, 180].

    A camera panned past the antimeridian reports unwrapped longitudes (170
    to 190). Wrapping turns that into 170 to -170, which is the crossing form
    every geographic predicate here expects.
    """

    wrapped = math.fmod(value + 180.0, 360.0)
    if wrapped < 0.0:
        wrapped += 360.0
    return wrapped - 180.0


def geo_bbox_wraps(bbox: tuple[float, float, float, float]) -> bool:
    """True when the box crosses the antimeridian (min longitude > max)."""

    return bbox[0] > bbox[2]


def quantize_geo_bbox(
    bbox: tuple[float, float, float, float],
) -> tuple[float, float, float, float]:
    """Snap a geographic box outward onto its cache grid.

    Outward (floor the minima, ceil the maxima) so the served window always
    covers at least the requested viewport. Snapping inward would leave a
    hairline of the viewport unserved at every tile edge.

    The grid is derived from the box's own span rather than fixed, so two
    viewports a pixel apart land on the same cell and share an artifact. See
    :data:`GEO_BBOX_CELLS_ACROSS` for why a fixed quantum cached nothing above
    street level.

    Each axis snaps on its own cell: a wide, short viewport is the normal shape
    of a pane, and forcing one square cell would widen the short axis by far
    more than the span it is trying to quantize.
    """

    min_x, min_y, max_x, max_y = bbox
    # A wrapping box arrives as min_x > max_x (170 .. -170), so a plain
    # subtraction is NEGATIVE and the floor in geo_bbox_cell_size would swallow
    # it -- handing every Pacific viewport the smallest cell and none of the
    # reuse. Modulo 360 recovers the real span across the seam.
    wraps = max_x < min_x
    lon_span = (max_x - min_x) % 360.0 if wraps else max_x - min_x
    cell_x = geo_bbox_cell_size(lon_span)
    cell_y = geo_bbox_cell_size(max_y - min_y)
    snapped_min_x = _clamp(_floor_to_cell(min_x, cell_x), GEO_LON_MIN, GEO_LON_MAX)
    snapped_max_x = _clamp(_ceil_to_cell(max_x, cell_x), GEO_LON_MIN, GEO_LON_MAX)
    snapped_y = (
        _clamp(_floor_to_cell(min_y, cell_y), GEO_LAT_MIN, GEO_LAT_MAX),
        _clamp(_ceil_to_cell(max_y, cell_y), GEO_LAT_MIN, GEO_LAT_MAX),
    )
    if wraps and snapped_min_x <= snapped_max_x:
        # Snapping widened both edges past each other, so the box no longer
        # wraps -- and a box that stopped wrapping is not a wider version of
        # the request, it is the COMPLEMENT of it. A viewport spanning almost
        # the whole world would be served as the sliver between its edges,
        # which draws as an empty map rather than an error. The whole
        # longitude range is the only value that still covers what was asked
        # for.
        return (GEO_LON_MIN, snapped_y[0], GEO_LON_MAX, snapped_y[1])
    return (snapped_min_x, snapped_y[0], snapped_max_x, snapped_y[1])


def geo_bbox_token(bbox: tuple[float, float, float, float] | None) -> str:
    """Stable string identity for a quantized geographic box."""

    if bbox is None:
        return _GEO_WORLD_BBOX_TOKEN
    quantized = quantize_geo_bbox(bbox)
    return ",".join(f"{value + 0.0:.4f}" for value in quantized)


def window_space_suffix(
    *,
    space: Space,
    bbox: tuple[float, float, float, float] | None,
) -> str:
    """Suffix that makes a window key space- and viewport-specific.

    Empty for an unbounded relational window, so those keys stay exactly as
    they were. Any other combination gets both tokens: without the bbox token
    every viewport of a geographic pane collides on one entry and serves
    another region's nodes.
    """

    if space == SPACE_PROJECTION and bbox is None:
        return ""
    return f":{space_token(space) or SPACE_PROJECTION}:{geo_bbox_token(bbox)}"


def geo_bbox_cell_size(span: float) -> float:
    """Grid cell a box of this span snaps onto.

    A POWER OF TWO, so the grids of neighbouring zoom levels nest instead of
    sliding past each other: a cell either stays put or halves as the operator
    zooms, and a box does not re-snap merely because the span drifted by a
    percent. Floored at :data:`GEO_BBOX_QUANTUM_DEGREES` so the tightest
    viewports keep the ~11 m behaviour they already had, which is the one range
    where the old fixed quantum was doing its job.
    """

    # The exponent is clamped, not the result: flooring to a power of two can
    # land BELOW the quantum floor (1e-4 floors to 2^-14), which would mint
    # keys for boxes finer than the coordinates they filter.
    min_exponent = math.ceil(math.log2(GEO_BBOX_QUANTUM_DEGREES))
    if not math.isfinite(span) or span <= 0.0:
        # Degenerate or nonsensical: the floor cell is the only safe answer, and
        # returning it beats letting log2 raise on a caller's bad box.
        return 2.0**min_exponent
    target = max(span / GEO_BBOX_CELLS_ACROSS, GEO_BBOX_QUANTUM_DEGREES)
    return 2.0 ** max(math.floor(math.log2(target)), min_exponent)


def _floor_to_cell(value: float, cell: float) -> float:
    return math.floor(value / cell) * cell


def _ceil_to_cell(value: float, cell: float) -> float:
    return math.ceil(value / cell) * cell


def _clamp(value: float, low: float, high: float) -> float:
    return min(max(value, low), high)


__all__ = [
    "GEO_BBOX_CELLS_ACROSS",
    "GEO_BBOX_QUANTUM_DEGREES",
    "GEO_LAT_MAX",
    "GEO_LAT_MIN",
    "GEO_LON_MAX",
    "GEO_LON_MIN",
    "SPACE_LNGLAT",
    "SPACE_PROJECTION",
    "Space",
    "coerce_space",
    "geo_bbox_cell_size",
    "geo_bbox_token",
    "geo_bbox_wraps",
    "normalize_longitude",
    "quantize_geo_bbox",
    "space_token",
    "window_space_suffix",
]
