"""One reading of "is this cell a geometry", shared by the two surfaces.

A CSV column ingested as GEOMETRY and an entity property bound as a geometry
are routinely the same data. Two parsers meant a value the DataTable stored
could be one the geo binding refused, with nothing on either surface to say
which of them read it differently, so these tests pin that both go through
``core/geometry_values`` and agree value for value.
"""

from __future__ import annotations

import pytest

from backend.core.geometry_values import MAX_GEOMETRY_VALUE_BYTES, parse_geometry_value
from backend.core.tables.ingestion.column_schema import _coerce_geometry_value
from backend.modules.ontology.geo.bindings import GeoBinding
from backend.modules.ontology.geo.placement import resolve_entity_placement

pytestmark = pytest.mark.unit

_SQUARE_WKT = "POLYGON ((-86.6 34.7, -86.5 34.7, -86.5 34.8, -86.6 34.8, -86.6 34.7))"
_POINT_GEOJSON = '{"type": "Point", "coordinates": [-86.58, 34.73]}'

_GEOMETRY_BINDING = GeoBinding(kind="wkt", geometry_property="footprint")


@pytest.mark.parametrize(
    "value",
    [
        _SQUARE_WKT,
        _POINT_GEOJSON,
        {"type": "Point", "coordinates": [-86.58, 34.73]},
        "  POINT (1 2)  ",
    ],
)
def test_a_value_either_surface_accepts_is_accepted_by_both(value: object) -> None:
    """The whole point of one parser: no value places but fails to ingest."""

    ingested = _coerce_geometry_value(value)
    placement = resolve_entity_placement({"footprint": value}, _GEOMETRY_BINDING)

    assert ingested is not None
    assert placement.placed
    # And they agree on WHICH geometry it is, not merely that there is one.
    assert placement.geometry_wkt == ingested


@pytest.mark.parametrize(
    "value",
    [
        "not a geometry",
        "",
        "   ",
        None,
        42,
        {"type": "Nonsense", "coordinates": []},
        "POLYGON ((0 0, 1 1))",
    ],
)
def test_a_value_either_surface_refuses_is_refused_by_both(value: object) -> None:
    assert _coerce_geometry_value(value) is None
    placement = resolve_entity_placement({"footprint": value}, _GEOMETRY_BINDING)
    assert not placement.placed


def test_the_size_ceiling_is_one_number_applied_on_both_sides() -> None:
    """A multi-megabyte WKT string is a data error, not a parse to attempt.

    Declared once: a cap that each surface repeated is a cap that drifts, and
    the drifted state is a polygon the table stores and the map cannot read.
    """

    ring = ", ".join(f"{index % 90}.0 {index % 80}.0" for index in range(200_000))
    oversized = f"POLYGON (({ring}, 0.0 0.0))"
    assert len(oversized.encode("utf-8")) > MAX_GEOMETRY_VALUE_BYTES

    assert parse_geometry_value(oversized) is None
    assert _coerce_geometry_value(oversized) is None
    assert not resolve_entity_placement({"footprint": oversized}, _GEOMETRY_BINDING).placed


def test_the_ingest_path_degrades_where_the_binding_raises(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The one thing the callers legitimately disagree about.

    shapely is a hard dependency of every image that runs the API, so a
    geometry binding that could not import it must fail loudly rather than
    report a whole project unplaceable. One ingested column must not fail an
    unrelated pipeline for the same reason.
    """

    import builtins

    real_import = builtins.__import__

    def _no_shapely(name: str, *args: object, **kwargs: object):
        if name.startswith("shapely"):
            raise ImportError("shapely is not installed")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _no_shapely)

    assert parse_geometry_value(_SQUARE_WKT, require_shapely=False) is None
    with pytest.raises(ImportError):
        parse_geometry_value(_SQUARE_WKT)
