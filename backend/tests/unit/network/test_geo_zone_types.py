"""Which entity types the map paints as zones, and the binding flag behind it."""

from __future__ import annotations

import pytest

from backend.modules.ontology.entity_types.validation import (
    InvalidPropertyError,
    validate_geo_binding,
)
from backend.modules.ontology.geo.bindings import GeoBinding, geo_binding_from_config
from backend.modules.ontology.geo.zones import ALWAYS_ZONE_TYPES, drawable_zone_types

_GEOMETRY_PROPERTIES = [{"name": "footprint", "type": "geometry"}]


def test_shape_bound_types_draw_unless_they_opt_out() -> None:
    bindings = {
        "county": GeoBinding(kind="geojson", geometry_property="footprint"),
        "warning": GeoBinding(kind="wkt", geometry_property="footprint"),
        "site": GeoBinding(kind="geojson", geometry_property="footprint", draw_shape=False),
        "facility": GeoBinding(kind="lat_lon", lat_property="lat", lon_property="lon"),
        "geofence": GeoBinding(kind="geojson", geometry_property="footprint"),
    }
    assert drawable_zone_types(bindings) == [*ALWAYS_ZONE_TYPES, "county", "warning"]


def test_an_unbound_project_still_draws_its_fences_and_routes() -> None:
    assert drawable_zone_types({}) == list(ALWAYS_ZONE_TYPES)


def test_the_flag_parses_with_on_as_its_default() -> None:
    on = geo_binding_from_config({"kind": "geojson", "geometry_property": "footprint"})
    off = geo_binding_from_config(
        {"kind": "geojson", "geometry_property": "footprint", "draw_shape": False}
    )
    junk = geo_binding_from_config(
        {"kind": "wkt", "geometry_property": "footprint", "draw_shape": "no"}
    )
    assert on is not None and on.draw_shape is True
    assert off is not None and off.draw_shape is False
    assert junk is not None and junk.draw_shape is True


def test_the_flag_validates_as_a_boolean_on_geometry_kinds_only() -> None:
    validate_geo_binding(
        {"kind": "geojson", "geometry_property": "footprint", "draw_shape": False},
        properties=_GEOMETRY_PROPERTIES,
    )
    with pytest.raises(InvalidPropertyError, match="draw_shape"):
        validate_geo_binding(
            {"kind": "geojson", "geometry_property": "footprint", "draw_shape": "no"},
            properties=_GEOMETRY_PROPERTIES,
        )
    with pytest.raises(InvalidPropertyError, match="unknown key"):
        validate_geo_binding(
            {"kind": "lat_lon", "lat_property": "lat", "lon_property": "lon", "draw_shape": True},
            properties=[{"name": "lat", "type": "number"}, {"name": "lon", "type": "number"}],
        )
