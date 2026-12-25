"""One answer to "is this cell a geometry, and which one".

Two surfaces ask it of the same user-supplied values: the DataTable GEOMETRY
ingest path (``core/tables/ingestion/column_schema``) coercing a column, and
the ontology geo binding (``modules/ontology/geo/placement``) resolving an
entity property into a position. A CSV column ingested as GEOMETRY and an
entity property bound as a geometry are routinely the SAME data, so two
implementations means a geometry the table stores can be one the map refuses,
and the operator has no way to see which of the two read it differently.

The size ceiling belongs here for the same reason. A multi-megabyte WKT string
in a cell is a data error, and parsing it costs more than every other value in
the row combined; a cap declared twice is a cap that drifts.

The two callers differ in ONE thing, which is what the flag is for: what to do
when shapely is not importable. The geo binding raises, because shapely is a
hard dependency of every image that runs the API and a whole project's
facilities silently failing to place is worse than a loud boot error. The
ingest path degrades the cell to NULL, because failing an unrelated pipeline
over one column is worse than losing it. That is a caller's decision, not a
reason for a second parser.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping
from typing import Any

logger = logging.getLogger(__name__)

# Cell ceiling, in bytes of UTF-8 payload, applied to both the string and the
# GeoJSON-mapping forms before shapely is handed anything.
MAX_GEOMETRY_VALUE_BYTES = 1 * 1024 * 1024


def parse_geometry_value(value: Any, *, require_shapely: bool = True) -> Any | None:
    """Coerce a WKT string, GeoJSON string or GeoJSON mapping to a geometry.

    Returns ``None`` for anything that is not a geometry this system will
    accept: a blank value, an oversized one, a type that cannot carry one, or
    a payload shapely refuses. Never raises on the value itself -- an
    unparseable cell is an outcome the callers report, not an exception.

    ``require_shapely`` decides the one thing the callers disagree about. With
    it set, a missing shapely raises ``ImportError``; without it, the value
    degrades to ``None`` and the absence is logged once per call site.
    """

    try:
        from shapely import from_geojson, from_wkt
        from shapely.errors import ShapelyError
        from shapely.geometry.base import BaseGeometry
    except ImportError as exc:  # pragma: no cover - shapely is a hard dependency
        if require_shapely:
            raise ImportError(
                "shapely is required to read wkt/geojson geometry values; "
                "without it every geometry-bound entity would be silently "
                "unplaceable"
            ) from exc
        logger.warning("shapely not installed; geometry values degrade to NULL")
        return None

    if isinstance(value, BaseGeometry):
        return value
    if isinstance(value, Mapping):
        try:
            payload = json.dumps(value)
        except (TypeError, ValueError):
            return None
    elif isinstance(value, str):
        payload = value.strip()
    else:
        return None
    if not payload or len(payload.encode("utf-8")) > MAX_GEOMETRY_VALUE_BYTES:
        return None
    # A GeoJSON payload is the only one that can start with a brace, so this
    # is a dispatch rather than a fallback chain: a string that fails as
    # GeoJSON is not then retried as WKT, because no WKT begins with "{".
    if payload.startswith("{"):
        try:
            return from_geojson(payload)
        except (ShapelyError, ValueError, TypeError):
            return None
    try:
        return from_wkt(payload)
    except (ShapelyError, ValueError, TypeError):
        return None


__all__ = ["MAX_GEOMETRY_VALUE_BYTES", "parse_geometry_value"]
