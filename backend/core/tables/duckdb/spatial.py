"""Spatial predicates pushed into DuckDB over Parquet/Iceberg DataTables.

Entity containment and DataTable containment are different execution paths and
this module is only the second one. An entity's position lives in
``entity_geo_positions`` and is answered with an indexed Postgres bounding-box
probe plus a shapely refine. A DataTable's geometry lives in a GEOMETRY column
inside Parquet, so it is answered here, by DuckDB.

Three things this module is careful about.

**Availability is discovered lazily, once, and reported.** ``INSTALL spatial``
makes an outbound HTTPS request to ``extensions.duckdb.org`` on a cold process.
Probing at import time would put that call in API boot, in worker boot and in
pytest collection, where it is a multi-second stall on a good host and a hang
on a network-restricted one. So the probe runs at first spatial use, caches its
answer for the process, and logs the outcome exactly once.

**Degradation is visible, never silent.** When the extension is unavailable the
predicate builder emits only what it can push down and reports
``pushed_down=False``; the caller refines every returned row in Python with
shapely and the response carries ``spatial_pushdown: false``. What must never
happen is a spatially-filtered question answered with an unfiltered or
arbitrarily-shortened row set that looks like an answer.

**Nothing user-supplied is interpolated.** The GeoJSON region and every
ordinate travel as DuckDB bind parameters. The only strings this module formats
into SQL are column identifiers, quoted by ``sql_safety.quote_ident`` -- the
one quoter in the repo, which is where it stays.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Optional, Sequence

from backend.core.security.sql_safety import quote_ident

logger = logging.getLogger(__name__)

# Hard ceiling on a spatial clip result. Enforced on the Arrow table BEFORE
# any table is created, so an over-cap clip produces no partial output at all
# rather than a table that silently stops at the cap.
MAX_SPATIAL_CLIP_ROWS = 2_000_000

# Materialized bounds of the single GEOMETRY column: the envelope a table can
# carry so Parquet row-group statistics prune whole groups before any ST_ call.
# Flat DOUBLE columns rather than a struct: row-group statistics do not prune
# on struct fields. No ingest path writes them today, so the prefilter below is
# opportunistic -- ``has_geometry_bounds_columns`` is what decides. They are
# named here because the surfaces that hide Lodge's own columns from listings
# and from a clip's output must agree on the list (``api/tables/schema.py``,
# ``api/network/geo.py``).
INTERNAL_GEOM_MINX_COLUMN = "__lodge_geom_minx"
INTERNAL_GEOM_MINY_COLUMN = "__lodge_geom_miny"
INTERNAL_GEOM_MAXX_COLUMN = "__lodge_geom_maxx"
INTERNAL_GEOM_MAXY_COLUMN = "__lodge_geom_maxy"

INTERNAL_GEOM_BOUNDS_COLUMNS: tuple[str, ...] = (
    INTERNAL_GEOM_MINX_COLUMN,
    INTERNAL_GEOM_MINY_COLUMN,
    INTERNAL_GEOM_MAXX_COLUMN,
    INTERNAL_GEOM_MAXY_COLUMN,
)

GEOMETRY_COLUMN_TYPE = "GEOMETRY"

_spatial_available: Optional[bool] = None


class SpatialColumnError(ValueError):
    """The table's geometry columns cannot serve a spatial question."""


@dataclass(frozen=True)
class SpatialPredicate:
    """A WHERE fragment plus its bind parameters.

    ``sql`` is always a complete boolean expression, ``"TRUE"`` when nothing
    could be pushed down at all. ``pushed_down`` answers "was the exact
    geometry test evaluated in DuckDB"; ``bbox_pushed_down`` answers the
    weaker "was the row set at least narrowed by the envelope". A caller with
    ``pushed_down=False`` MUST refine in Python.
    """

    sql: str
    params: list[Any] = field(default_factory=list)
    pushed_down: bool = False
    bbox_pushed_down: bool = False


def spatial_available() -> bool:
    """Whether duckdb-spatial can be loaded in this process.

    Cached for the process lifetime. A negative answer is cached too: retrying
    an outbound install on every clip would turn one offline host into one
    stalled request per clip.

    The install itself is ``connection._load_extensions``, which is what every
    real query connection runs; a second copy of the INSTALL/LOAD statement and
    its degradation handling could report "available" for an extension set the
    query path does not actually load. What is left here is the PROBE: whether
    an ST_ function resolves after that loader has had its turn.
    """

    global _spatial_available
    if _spatial_available is not None:
        return _spatial_available

    try:
        import duckdb
    except ImportError:
        logger.warning("duckdb is not installed; spatial push-down is unavailable")
        _spatial_available = False
        return _spatial_available

    from backend.core.tables.duckdb.connection import _load_extensions

    con = None
    try:
        con = duckdb.connect(":memory:")
        _load_extensions(con)
        con.execute("SELECT ST_GeomFromText('POINT(0 0)')")
        _spatial_available = True
        logger.info("duckdb-spatial is available; spatial filters push down")
    except Exception as exc:
        _spatial_available = False
        logger.warning(
            "duckdb-spatial is unavailable (%s); spatial filters refine in Python",
            exc,
        )
    finally:
        if con is not None:
            con.close()
    return _spatial_available


def reset_spatial_availability_cache() -> None:
    """Forget the probe result.

    The cache is per process and deliberately sticky, which makes the
    air-gapped case untestable without a way back: a test that stubs the
    extension loader would otherwise poison every later test in the process,
    and, run second, would read the cached ``True`` and quietly exercise the
    pushed-down path twice. ``tests/api/test_network_geo_spatial_clip`` resets
    around every test in the module for exactly that reason.
    """

    global _spatial_available
    _spatial_available = None


def geometry_column_name(columns: Sequence[Any] | None) -> Optional[str]:
    """The table's GEOMETRY column, or None.

    A DataTable may declare at most ONE GEOMETRY column. That constraint is
    what makes the four bounds columns statically enumerable, which is what
    lets ``is_internal_column`` stay the closed literal set it is instead of a
    prefix predicate that would leak internals into ``SELECT *`` and exports.
    Raises when a table somehow carries two, rather than silently picking one.
    """

    found = [
        str(column["name"])
        for column in columns or []
        if isinstance(column, dict)
        and str(column.get("type", "")).upper() == GEOMETRY_COLUMN_TYPE
        and column.get("name")
    ]
    if not found:
        return None
    if len(found) > 1:
        raise SpatialColumnError(
            "a datatable may declare at most one GEOMETRY column; found " + ", ".join(sorted(found))
        )
    return found[0]


def has_geometry_bounds_columns(columns: Sequence[Any] | None) -> bool:
    """Whether the materialized envelope columns are present on this table."""

    names = {
        str(column["name"])
        for column in columns or []
        if isinstance(column, dict) and column.get("name")
    }
    return all(bounds in names for bounds in INTERNAL_GEOM_BOUNDS_COLUMNS)


def build_spatial_predicate(
    *,
    geometry_column: str,
    bbox: tuple[float, float, float, float] | None = None,
    polygon_geojson: str | None = None,
    has_bounds_columns: bool = False,
) -> SpatialPredicate:
    """Build the WHERE fragment for a geometry containment question.

    ``bbox`` is ``(min_lon, min_lat, max_lon, max_lat)`` and is the envelope of
    ``polygon_geojson`` when both are given.

    Two layers, in this order:

    1. The ordinate prefilter against the materialized bounds columns. Pure
       DOUBLE comparisons, so Parquet row-group statistics prune before a
       single geometry is parsed. Only emitted when ingest actually
       materialized those columns.
    2. ``ST_Intersects`` against the region. ``intersects``, not ``within``: a
       facility footprint or a supply corridor straddling the drawn boundary
       is inside the question, and dropping it is a silently wrong map.

    Every geometry parse is wrapped in ``TRY()``. One malformed WKT cell in a
    ten-million-row table must not 500 the pane; it drops out of the result,
    which is the same outcome as a geometry that does not intersect.
    """

    quoted_geometry = quote_ident(geometry_column)
    clauses: list[str] = []
    params: list[Any] = []
    bbox_pushed_down = False

    if bbox is not None and has_bounds_columns:
        min_lon, min_lat, max_lon, max_lat = bbox
        # Through ``quote_ident`` like every other identifier in this module,
        # even though these four are module constants and so not injectable.
        # The invariant this file states is that ONE function quotes
        # identifiers here; an inline pair of quote characters beside it is
        # how the next column name -- which may not be a constant -- gets
        # written the same way.
        clauses.append(
            f"{quote_ident(INTERNAL_GEOM_MINX_COLUMN)} <= ? "
            f"AND {quote_ident(INTERNAL_GEOM_MAXX_COLUMN)} >= ? "
            f"AND {quote_ident(INTERNAL_GEOM_MINY_COLUMN)} <= ? "
            f"AND {quote_ident(INTERNAL_GEOM_MAXY_COLUMN)} >= ?"
        )
        params.extend([max_lon, min_lon, max_lat, min_lat])
        bbox_pushed_down = True

    pushed_down = False
    if polygon_geojson is not None and spatial_available():
        clauses.append(
            f"COALESCE(TRY(ST_Intersects(ST_GeomFromText({quoted_geometry}), "
            "ST_GeomFromGeoJSON(?))), FALSE)"
        )
        params.append(polygon_geojson)
        pushed_down = True

    if not clauses:
        return SpatialPredicate(sql="TRUE", params=[], pushed_down=False)
    return SpatialPredicate(
        sql=" AND ".join(f"({clause})" for clause in clauses),
        params=params,
        pushed_down=pushed_down,
        bbox_pushed_down=bbox_pushed_down,
    )


def refine_wkt_rows(
    wkt_values: Sequence[Any],
    geometry: Any,
) -> list[bool]:
    """Exact containment for WKT strings DuckDB could not test itself.

    Returns one boolean per input, in order. An unreadable geometry is False,
    matching the ``TRY()`` semantics of the pushed-down branch so the answer
    does not depend on which path served it.
    """

    from shapely import from_wkt

    from backend.modules.ontology.geo.polygon import prepared_geometry

    region = prepared_geometry(geometry)
    keep: list[bool] = []
    for value in wkt_values:
        if not isinstance(value, str) or not value.strip():
            keep.append(False)
            continue
        try:
            candidate = from_wkt(value)
        except Exception:
            keep.append(False)
            continue
        keep.append(candidate is not None and region.intersects(candidate))
    return keep


__all__ = [
    "GEOMETRY_COLUMN_TYPE",
    "INTERNAL_GEOM_BOUNDS_COLUMNS",
    "INTERNAL_GEOM_MAXX_COLUMN",
    "INTERNAL_GEOM_MAXY_COLUMN",
    "INTERNAL_GEOM_MINX_COLUMN",
    "INTERNAL_GEOM_MINY_COLUMN",
    "MAX_SPATIAL_CLIP_ROWS",
    "SpatialColumnError",
    "SpatialPredicate",
    "build_spatial_predicate",
    "geometry_column_name",
    "has_geometry_bounds_columns",
    "refine_wkt_rows",
    "reset_spatial_availability_cache",
    "spatial_available",
]
