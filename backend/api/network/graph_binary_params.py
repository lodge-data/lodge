"""Shared graph request parameter validation."""

from __future__ import annotations

import math

from fastapi import HTTPException, status

from backend.core.network.projections.windows.space import (
    GEO_LAT_MAX,
    GEO_LAT_MIN,
    GEO_LON_MAX,
    GEO_LON_MIN,
    SPACE_LNGLAT,
    SPACE_PROJECTION,
    Space,
    coerce_space,
    normalize_longitude,
)

MAX_CENTER_ENTITIES = 32
DEFAULT_BINARY_MAX_NODES = 100_000
DEFAULT_BINARY_MAX_EDGES = 200_000


def bounded_binary_read_limits(
    *,
    overview: bool,
    ids_only: bool,
    max_nodes: int | None,
    max_edges: int | None,
) -> tuple[int | None, int | None]:
    """Keep ordinary HTTP graph reads inside the browser render envelope.

    Overview and identifier artifacts are distinct bounded shapes. Every other
    request is a graph window, including requests from clients that predate the
    explicit limit parameters. Full artifacts remain worker/cache primitives;
    omission at the public API boundary must never mean "send everything".
    """

    if overview or ids_only:
        return max_nodes, max_edges
    return (
        min(max_nodes, DEFAULT_BINARY_MAX_NODES)
        if max_nodes is not None
        else DEFAULT_BINARY_MAX_NODES,
        min(max_edges, DEFAULT_BINARY_MAX_EDGES)
        if max_edges is not None
        else DEFAULT_BINARY_MAX_EDGES,
    )


def _build_project_graph(*args, **kwargs):
    import backend.api.network as facade

    return facade.build_project_graph(*args, **kwargs)


def _resolve_space(value: str | None) -> Space:
    space = coerce_space(value)
    if space is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"space must be {SPACE_PROJECTION!r} or {SPACE_LNGLAT!r}",
        )
    return space


def _resolve_bbox(
    *,
    space: Space,
    min_x: float | None,
    min_y: float | None,
    max_x: float | None,
    max_y: float | None,
) -> tuple[float, float, float, float] | None:
    """Turn four viewport ordinates into the box the loaders expect.

    In the projection space the corners are normalised by min/max, which
    tolerates an inverted drag. In ``lnglat`` the x axis is deliberately NOT
    normalised: a viewport crossing the antimeridian arrives as
    ``min_x=170, max_x=-170``, and min/max-ing it would turn the visible
    Pacific strip into everything except the visible Pacific strip. The
    latitude axis has no such wrap and is still normalised.

    Longitudes are wrapped into [-180, 180] rather than rejected, because a
    camera panned past the antimeridian reports unwrapped values (170 to 190)
    and rejecting those would 422 a perfectly ordinary pan.
    """

    if min_x is None or min_y is None or max_x is None or max_y is None:
        return None
    # Pydantic coerces "inf"/"nan" into a float without complaint, and neither
    # survives what comes next: ``math.fmod(inf + 180.0, 360.0)`` raises, and a
    # NaN ordinate reaches ``geo_bbox_token``'s ``math.floor`` and raises there.
    # Both surface as a 500 on an ordinary query string, so reject the whole
    # non-finite family up front rather than relying on the latitude range test
    # (which happens to catch NaN by comparison, and misses infinities on x).
    for ordinate in (min_x, min_y, max_x, max_y):
        if not math.isfinite(ordinate):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"viewport ordinate {ordinate} is not a finite number",
            )
    if space == SPACE_PROJECTION:
        return (
            min(min_x, max_x),
            min(min_y, max_y),
            max(min_x, max_x),
            max(min_y, max_y),
        )
    for latitude in (min_y, max_y):
        if not GEO_LAT_MIN <= latitude <= GEO_LAT_MAX:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"latitude {latitude} is outside [{GEO_LAT_MIN}, {GEO_LAT_MAX}]",
            )
    # A viewport at least one full turn wide already covers every longitude, so
    # it must not be wrapped: ``normalize_longitude`` maps BOTH -180 and 180 to
    # -180, which collapses the whole-world box to zero width and makes the
    # predicate ``geo_x >= -180 AND geo_x <= -180`` match nothing. That is the
    # camera a geographic pane opens on, and the pane cannot recover from it on
    # its own -- with no nodes there are no bounds to fit, so it never leaves
    # the world view. Return the full range unwrapped.
    if abs(max_x - min_x) >= GEO_LON_MAX - GEO_LON_MIN:
        return (GEO_LON_MIN, min(min_y, max_y), GEO_LON_MAX, max(min_y, max_y))
    return (
        normalize_longitude(min_x),
        min(min_y, max_y),
        normalize_longitude(max_x),
        max(min_y, max_y),
    )
