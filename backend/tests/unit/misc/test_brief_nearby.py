"""The nearby section reads each type through its own declared geo binding."""

from __future__ import annotations

from backend.models.knowledge.entity_type_definitions import (
    GEO_BINDING_KIND_GEOJSON,
    GEO_BINDING_KIND_LAT_LON,
    GEO_BINDING_KIND_WKT,
)
from backend.modules.ontology.geo.bindings import GeoBinding
from backend.modules.ontology.insights.nearby import geometry_sql, subject_geometry_sql


def _binding(kind: str, **fields) -> GeoBinding:
    return GeoBinding(kind=kind, **fields)


def test_each_binding_kind_reads_its_own_property_and_nothing_else() -> None:
    assert "ST_GeomFromGeoJSON(o.properties->>:geometry_property)" in geometry_sql(
        _binding(GEO_BINDING_KIND_GEOJSON, geometry_property="geom"), alias="o"
    )
    assert "ST_GeomFromText(o.properties->>:geometry_property, 4326)" in geometry_sql(
        _binding(GEO_BINDING_KIND_WKT, geometry_property="wkt"), alias="o"
    )
    lat_lon = geometry_sql(
        _binding(GEO_BINDING_KIND_LAT_LON, lat_property="lat", lon_property="lon"), alias="o"
    )
    assert ":lon_property" in lat_lon and ":lat_property" in lat_lon
    assert geometry_sql(_binding(GEO_BINDING_KIND_LAT_LON), alias="o") is None


def test_the_subject_is_placed_from_the_properties_it_may_show() -> None:
    sql, params = subject_geometry_sql(
        _binding(GEO_BINDING_KIND_LAT_LON, lat_property="lat", lon_property="lon"),
        {"lat": "26.5", "lon": 56.25},
    )
    assert "ST_MakePoint(:subject_lon, :subject_lat)" in sql
    assert params == {"subject_lon": 56.25, "subject_lat": 26.5}
    geo = subject_geometry_sql(
        _binding(GEO_BINDING_KIND_GEOJSON, geometry_property="geom"),
        {"geom": {"type": "Point", "coordinates": [56.25, 26.5]}},
    )
    assert geo is not None and '"coordinates": [56.25, 26.5]' in geo[1]["subject_geometry"]
    # A withheld or malformed position places nothing rather than raising.
    assert (
        subject_geometry_sql(_binding(GEO_BINDING_KIND_GEOJSON, geometry_property="geom"), {})
        is None
    )
    assert (
        subject_geometry_sql(
            _binding(GEO_BINDING_KIND_LAT_LON, lat_property="lat", lon_property="lon"),
            {"lat": "north", "lon": None},
        )
        is None
    )
