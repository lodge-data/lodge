"""Resolve one entity's properties into a position, or into a stated reason.

Pure: no session, no I/O. Every outcome is typed -- an entity that cannot be
placed produces a ``Placement`` naming why, never a dropped row and never a
coordinate the data did not contain. There is no clamping and no ``(0, 0)``
fallback; a null-island cluster on a facilities map is a correctness bug.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from backend.core.geometry_values import parse_geometry_value
from backend.models.knowledge.entity_geo_positions import (
    PLACEMENT_REASON_GEOMETRY_EMPTY,
    PLACEMENT_REASON_GEOMETRY_UNPARSED,
    PLACEMENT_REASON_LATITUDE_RANGE,
    PLACEMENT_REASON_LONGITUDE_RANGE,
    PLACEMENT_REASON_MISSING_PROPERTY,
    PLACEMENT_REASON_NON_NUMERIC,
    PLACEMENT_STATUS_MISSING,
    PLACEMENT_STATUS_OUT_OF_RANGE,
    PLACEMENT_STATUS_PLACED,
    PLACEMENT_STATUS_UNPARSED,
)
from backend.models.knowledge.entity_type_definitions import GEO_BINDING_KIND_LAT_LON
from backend.modules.ontology.geo.bindings import GeoBinding


@dataclass(frozen=True)
class Placement:
    """The outcome of resolving one entity against one binding."""

    status: str
    reason: str | None = None
    lon: float | None = None
    lat: float | None = None
    envelope: tuple[float, float, float, float] | None = None
    geometry_wkt: str | None = None

    @property
    def placed(self) -> bool:
        return self.status == PLACEMENT_STATUS_PLACED


def resolve_entity_placement(
    properties: Mapping[str, Any] | None,
    binding: GeoBinding,
    *,
    history: tuple[float, float] | None = None,
    missing_reason: str = PLACEMENT_REASON_MISSING_PROPERTY,
) -> Placement:
    """Resolve ``properties`` against ``binding``.

    ``history`` is the entity's latest known ``(lat, lon)`` from its location
    history; it fills a bound coordinate only where the property bag has no
    present value, because a value someone wrote on the entity is its own
    claim. ``missing_reason`` is what a type that keeps location history
    reports when neither source has a coordinate.
    """

    values = properties or {}
    if binding.kind == GEO_BINDING_KIND_LAT_LON:
        return _resolve_lat_lon(values, binding, history, missing_reason)
    return _resolve_geometry(values, binding)


def _resolve_lat_lon(
    properties: Mapping[str, Any],
    binding: GeoBinding,
    history: tuple[float, float] | None,
    missing_reason: str,
) -> Placement:
    raw_lat = _present_value(properties, binding.lat_property)
    raw_lon = _present_value(properties, binding.lon_property)
    if history is not None:
        raw_lat = history[0] if raw_lat is None else raw_lat
        raw_lon = history[1] if raw_lon is None else raw_lon
    if raw_lat is None or raw_lon is None:
        return Placement(
            status=PLACEMENT_STATUS_MISSING,
            reason=missing_reason,
        )
    lat = strict_float(raw_lat)
    lon = strict_float(raw_lon)
    if lat is None or lon is None:
        return Placement(
            status=PLACEMENT_STATUS_UNPARSED,
            reason=PLACEMENT_REASON_NON_NUMERIC,
        )
    if not -90.0 <= lat <= 90.0:
        return Placement(
            status=PLACEMENT_STATUS_OUT_OF_RANGE,
            reason=PLACEMENT_REASON_LATITUDE_RANGE,
        )
    if not -180.0 <= lon <= 180.0:
        return Placement(
            status=PLACEMENT_STATUS_OUT_OF_RANGE,
            reason=PLACEMENT_REASON_LONGITUDE_RANGE,
        )
    return Placement(
        status=PLACEMENT_STATUS_PLACED,
        lon=lon,
        lat=lat,
        envelope=(lon, lat, lon, lat),
    )


def _resolve_geometry(properties: Mapping[str, Any], binding: GeoBinding) -> Placement:
    raw = _present_value(properties, binding.geometry_property)
    if raw is None:
        return Placement(
            status=PLACEMENT_STATUS_MISSING,
            reason=PLACEMENT_REASON_MISSING_PROPERTY,
        )
    # Raises rather than degrading when shapely is missing: a whole project's
    # facilities silently failing to place is worse than a loud boot error.
    geometry = parse_geometry_value(raw)
    if geometry is None:
        return Placement(
            status=PLACEMENT_STATUS_UNPARSED,
            reason=PLACEMENT_REASON_GEOMETRY_UNPARSED,
        )
    if geometry.is_empty:
        return Placement(
            status=PLACEMENT_STATUS_UNPARSED,
            reason=PLACEMENT_REASON_GEOMETRY_EMPTY,
        )
    # representative_point() is guaranteed to lie INSIDE the shape. A centroid
    # is not: for a crescent-shaped county or a multipart supplier footprint it
    # lands outside, which puts the marker in the wrong jurisdiction.
    point = geometry.representative_point()
    lon, lat = float(point.x), float(point.y)
    min_lon, min_lat, max_lon, max_lat = (float(value) for value in geometry.bounds)
    if not all(math.isfinite(value) for value in (lon, lat, min_lon, min_lat, max_lon, max_lat)):
        return Placement(
            status=PLACEMENT_STATUS_UNPARSED,
            reason=PLACEMENT_REASON_GEOMETRY_UNPARSED,
        )
    if not (-90.0 <= lat <= 90.0 and -90.0 <= min_lat <= 90.0 and -90.0 <= max_lat <= 90.0):
        return Placement(
            status=PLACEMENT_STATUS_OUT_OF_RANGE,
            reason=PLACEMENT_REASON_LATITUDE_RANGE,
        )
    if not (-180.0 <= lon <= 180.0 and -180.0 <= min_lon <= 180.0 and -180.0 <= max_lon <= 180.0):
        return Placement(
            status=PLACEMENT_STATUS_OUT_OF_RANGE,
            reason=PLACEMENT_REASON_LONGITUDE_RANGE,
        )
    return Placement(
        status=PLACEMENT_STATUS_PLACED,
        lon=lon,
        lat=lat,
        envelope=(min_lon, min_lat, max_lon, max_lat),
        geometry_wkt=geometry.wkt,
    )


def _present_value(properties: Mapping[str, Any], name: str | None) -> Any | None:
    """The property's value, or ``None`` when the key is absent or blank.

    An empty string is treated as absent for the same reason
    ``_sync_target_property_values`` does: a CSV that left the cell blank has
    no coordinate, and reporting it as ``unparsed`` would send an operator
    hunting for a formatting bug that does not exist.
    """

    if not name:
        return None
    value = properties.get(name)
    if value is None:
        return None
    if isinstance(value, str) and not value.strip():
        return None
    return value


def strict_float(value: Any) -> float | None:
    """A coordinate or height, or ``None``. Deliberately NOT ``parse_property_value``.

    ``property_values.parsing._NUMBER_TOKEN`` uses ``.search`` and strips
    thousands separators, so it reads ``"43.07, -89.40"`` as ``43.07`` (silent
    wrong axis) and ``"-89,401"`` as ``-89401`` (off-world). A coordinate that
    is not exactly a number must fail loudly as ``non_numeric``.
    """

    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = float(value)
    elif isinstance(value, str):
        try:
            number = float(value.strip())
        except ValueError:
            return None
    else:
        return None
    return number if math.isfinite(number) else None


__all__ = ["Placement", "resolve_entity_placement", "strict_float"]
