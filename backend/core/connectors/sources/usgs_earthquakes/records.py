"""CSV parsing and row normalization for USGS earthquake feeds."""

from __future__ import annotations

import csv
import io
import json
import re
from collections.abc import Iterator
from typing import Any

_NUMERIC_COLUMNS = frozenset(
    {
        "latitude",
        "longitude",
        "depth",
        "mag",
        "nst",
        "gap",
        "dmin",
        "rms",
        "horizontal_error",
        "depth_error",
        "mag_error",
        "mag_nst",
    }
)

_CAMEL_BOUNDARY_RE = re.compile(r"([a-z0-9])([A-Z])")


def _normalize_column_name(name: str) -> str:
    if not name:
        return name
    return _CAMEL_BOUNDARY_RE.sub(r"\1_\2", name).lower()


def _coerce_numeric(value: str) -> Any:
    stripped = value.strip()
    if not stripped:
        return None
    try:
        return float(stripped)
    except ValueError:
        return stripped


def iter_earthquake_rows(text: str, *, include_geometry: bool) -> Iterator[dict[str, Any]]:
    reader = csv.DictReader(io.StringIO(text))
    for raw in reader:
        event_id = (raw.get("id") or "").strip()
        if not event_id:
            continue
        row: dict[str, Any] = {}
        for key, value in raw.items():
            if key is None:
                continue
            normalized = _normalize_column_name(key)
            if normalized in _NUMERIC_COLUMNS:
                row[normalized] = _coerce_numeric(value or "")
            else:
                row[normalized] = (value or "").strip() or None
        if include_geometry:
            _add_derived_geometry(row)
        yield row


def _add_derived_geometry(row: dict[str, Any]) -> None:
    lat = row.get("latitude")
    lon = row.get("longitude")
    if isinstance(lat, (int, float)) and isinstance(lon, (int, float)):
        row["geom_wkt"] = f"POINT({lon} {lat})"
        row["geom_geojson"] = json.dumps({"type": "Point", "coordinates": [lon, lat]})
    else:
        row["geom_wkt"] = None
        row["geom_geojson"] = None
