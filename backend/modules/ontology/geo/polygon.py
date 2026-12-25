"""The one server-side decoder for a caller-drawn region.

A polygon reaches the backend from three places: a query string on a graph
read, a request body on region select or spatial clip, and a persisted
workspace settings blob replayed by an agent. All three funnel through
:func:`decode_request_polygon` so the structural bounds, the validity repair
and the winding fix happen exactly once, in one place, with one set of limits.

Order matters and is the reason this is not four lines of shapely.

Structure is checked FIRST, before any geometry library sees the payload.
Vertex count, nesting depth, byte size and coordinate range are cheap integer
checks; ``shapely.from_geojson`` on a 40 MB nested blob is not. A caller who
can make the server allocate before it validates has a denial of service.

Validity is repaired SECOND, and only when the repair yields a pure polygon.
A self-intersecting bowtie is trivial to draw with two mouse gestures. In
shapely 2.x ``prepare()`` on such a geometry frequently does not raise: the
failure surfaces later either as a ``GEOSException`` deep inside a predicate
or, worse, as a silently wrong containment answer. ``make_valid`` on a bowtie
can also degrade to a ``GeometryCollection`` holding dangling lines, which is
not a region anybody drew. That case is a 422, not a silent narrowing.

Winding is fixed THIRD. RFC 7946 mandates a counter-clockwise exterior ring
and a deck-drawn ring can be either handedness. DuckDB's
``ST_GeomFromGeoJSON`` is the consumer that cares.

Containment semantics are ``intersects``, never ``within``: a facility
footprint or a supply corridor that straddles the drawn boundary must not
silently vanish. A point exactly on the boundary counts as inside.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

# Structural bounds. These bound work before shapely allocates.
#
# The vertex cap is what a POST body may carry. A hand-traced metro boundary
# or a coastline runs to a few thousand vertices, so the cap is generous;
# what it forbids is a machine-generated ring used as an allocation lever.
GEO_MAX_RING_VERTICES = 20_000
GEO_MAX_POLYGON_BYTES = 256 * 1024
GEO_MAX_NESTING_DEPTH = 8

# What a URL query string can actually deliver. This is NOT a policy choice:
# uvicorn/h11 caps an incomplete event at 16 KB and a fronting nginx caps the
# request line near 8 KB, so a `polygon=` parameter larger than this is
# rejected by the proxy with an opaque 414 before any handler runs. Callers
# above the cap get a 422 that names the POST surface instead.
GEO_QUERY_POLYGON_MAX_BYTES = 4 * 1024

_POLYGON_TYPES = ("Polygon", "MultiPolygon")


class PolygonError(ValueError):
    """The caller's region is not usable. Always a 422."""


class PolygonSupportUnavailableError(RuntimeError):
    """shapely is not importable, so no region can be honoured. A 503.

    Deliberately not degraded into "return everything" or "return nothing":
    both are a wrong answer to a drawn region rather than an outage.
    """


@dataclass(frozen=True)
class DecodedPolygon:
    """A caller region that is safe to hand to shapely and to DuckDB."""

    geometry: Any
    geojson: dict[str, Any]
    bounds: tuple[float, float, float, float]
    vertex_count: int
    repaired: bool

    @property
    def geojson_text(self) -> str:
        """Canonical GeoJSON text for ``ST_GeomFromGeoJSON``.

        Always produced from the repaired, oriented geometry, so what DuckDB
        evaluates is what shapely evaluates.
        """

        return json.dumps(self.geojson, separators=(",", ":"))


def decode_request_polygon(
    value: str | bytes | dict[str, Any],
    *,
    max_bytes: int = GEO_MAX_POLYGON_BYTES,
) -> DecodedPolygon:
    """Decode, bound, repair and orient a caller-supplied GeoJSON region.

    ``max_bytes`` is the transport's real ceiling: pass
    :data:`GEO_QUERY_POLYGON_MAX_BYTES` on a query-string path.

    Raises :class:`PolygonError` on anything a caller can fix and
    :class:`PolygonSupportUnavailableError` when shapely is missing.
    """

    payload = _structural_decode(value, max_bytes=max_bytes)
    geometry_type = payload.get("type")
    if geometry_type not in _POLYGON_TYPES:
        raise PolygonError(
            f"region must be a GeoJSON Polygon or MultiPolygon, got {geometry_type!r}"
        )
    rings = _rings(payload, geometry_type)
    vertex_count = sum(len(ring) for ring in rings)
    if vertex_count > GEO_MAX_RING_VERTICES:
        raise PolygonError(
            f"region has {vertex_count} vertices, above the {GEO_MAX_RING_VERTICES} limit"
        )

    from_geojson, make_valid, orient, mapping, polygon_types = _shapely()

    try:
        geometry = from_geojson(json.dumps(payload, separators=(",", ":")))
    except Exception as exc:
        raise PolygonError(f"region is not readable GeoJSON: {exc}") from exc
    if geometry is None or geometry.is_empty:
        raise PolygonError("region is empty")

    repaired = False
    if not geometry.is_valid:
        try:
            geometry = make_valid(geometry)
        except Exception as exc:
            raise PolygonError(
                "drawn region is self-intersecting and could not be repaired"
            ) from exc
        repaired = True
        if geometry is None or geometry.is_empty or not isinstance(geometry, polygon_types):
            # make_valid on a bowtie can return a GeometryCollection carrying
            # lines. That is not a region; narrowing it silently would filter
            # on something the analyst never drew.
            raise PolygonError("drawn region is self-intersecting and could not be repaired")

    geometry = orient(geometry, sign=1.0)
    return DecodedPolygon(
        geometry=geometry,
        geojson=mapping(geometry),
        bounds=tuple(float(value) for value in geometry.bounds),  # type: ignore[arg-type]
        vertex_count=vertex_count,
        repaired=repaired,
    )


def prepared_geometry(geometry: Any) -> Any:
    """Return ``geometry`` prepared for repeated predicate evaluation.

    Only ever called on the output of :func:`decode_request_polygon`, which is
    why preparing here is safe: the validity repair already happened.
    """

    from shapely import prepare

    prepare(geometry)
    return geometry


def _structural_decode(
    value: str | bytes | dict[str, Any],
    *,
    max_bytes: int,
) -> dict[str, Any]:
    if isinstance(value, dict):
        raw = json.dumps(value, separators=(",", ":")).encode("utf-8")
    elif isinstance(value, str):
        raw = value.encode("utf-8")
    else:
        raw = value
    if len(raw) > max_bytes:
        raise PolygonError(f"region payload is {len(raw)} bytes, above the {max_bytes} byte limit")
    try:
        payload = json.loads(raw)
    except ValueError as exc:
        raise PolygonError(f"region is not valid JSON: {exc}") from exc
    if not isinstance(payload, dict):
        raise PolygonError("region must be a GeoJSON geometry object")
    _assert_depth(payload, GEO_MAX_NESTING_DEPTH)
    return payload


def _assert_depth(node: Any, remaining: int) -> None:
    """Bound nesting before json structures are walked by anything else.

    ``json.loads`` already survived the payload, so this is not about parser
    recursion; it is about the coordinate walk below and about shapely's own
    recursive readers.
    """

    if remaining <= 0:
        raise PolygonError(f"region nesting exceeds {GEO_MAX_NESTING_DEPTH} levels")
    if isinstance(node, dict):
        for child in node.values():
            _assert_depth(child, remaining - 1)
    elif isinstance(node, list):
        for child in node:
            _assert_depth(child, remaining - 1)


def _rings(payload: dict[str, Any], geometry_type: str) -> list[list[Any]]:
    coordinates = payload.get("coordinates")
    if not isinstance(coordinates, list) or not coordinates:
        raise PolygonError("region has no coordinates")
    polygons = coordinates if geometry_type == "MultiPolygon" else [coordinates]
    rings: list[list[Any]] = []
    for polygon in polygons:
        if not isinstance(polygon, list) or not polygon:
            raise PolygonError("region polygon has no rings")
        for ring in polygon:
            rings.append(_validated_ring(ring))
    return rings


def _validated_ring(ring: Any) -> list[Any]:
    if not isinstance(ring, list) or len(ring) < 4:
        raise PolygonError("region ring needs at least four positions")
    for position in ring:
        if not isinstance(position, list) or len(position) < 2:
            raise PolygonError("region position must be [longitude, latitude]")
        lon, lat = position[0], position[1]
        if isinstance(lon, bool) or isinstance(lat, bool):
            raise PolygonError("region coordinates must be numbers")
        if not isinstance(lon, (int, float)) or not isinstance(lat, (int, float)):
            raise PolygonError("region coordinates must be numbers")
        if not -180.0 <= float(lon) <= 180.0:
            raise PolygonError(f"region longitude {lon} is outside [-180, 180]")
        if not -90.0 <= float(lat) <= 90.0:
            raise PolygonError(f"region latitude {lat} is outside [-90, 90]")
    if list(ring[0][:2]) != list(ring[-1][:2]):
        raise PolygonError("region ring must be closed")
    return ring


def _shapely() -> tuple[Any, Any, Any, Any, tuple[type, ...]]:
    try:
        from shapely import from_geojson, make_valid
        from shapely.geometry import MultiPolygon, Polygon, mapping
        from shapely.geometry.polygon import orient
    except ImportError as exc:  # pragma: no cover - shapely is a declared dep
        raise PolygonSupportUnavailableError(
            "shapely is not installed; geographic region selection is unavailable"
        ) from exc
    return from_geojson, make_valid, orient, mapping, (Polygon, MultiPolygon)


__all__ = [
    "GEO_MAX_NESTING_DEPTH",
    "GEO_MAX_POLYGON_BYTES",
    "GEO_MAX_RING_VERTICES",
    "GEO_QUERY_POLYGON_MAX_BYTES",
    "DecodedPolygon",
    "PolygonError",
    "PolygonSupportUnavailableError",
    "decode_request_polygon",
    "prepared_geometry",
]
