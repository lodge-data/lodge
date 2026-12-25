"""``temporal`` on property definitions and on a lat_lon geo binding: shape rules."""

from __future__ import annotations

import pytest

from backend.modules.ontology.entity_types.validation import (
    InvalidPropertyError,
    validate_geo_binding,
    validate_properties,
    validate_time_binding,
)
from backend.modules.ontology.geo.bindings import geo_binding_from_config

COORDS = [
    {"name": "lat", "type": "number"},
    {"name": "lon", "type": "number"},
    {"name": "footprint", "type": "geometry"},
]


def test_temporal_is_accepted_on_scalar_properties() -> None:
    validate_properties(
        [
            {"name": "location", "type": "string", "temporal": True},
            {"name": "headcount", "type": "number", "temporal": False},
            {"name": "status", "type": "enum", "enum_values": ["a"], "temporal": True},
        ]
    )


@pytest.mark.parametrize("value", ["yes", 1, None])
def test_temporal_must_be_a_boolean(value: object) -> None:
    with pytest.raises(InvalidPropertyError, match="'temporal' must be true or false"):
        validate_properties([{"name": "location", "type": "string", "temporal": value}])


def test_a_geometry_property_cannot_be_temporal() -> None:
    with pytest.raises(InvalidPropertyError, match="geometry.*cannot be temporal"):
        validate_properties([{"name": "footprint", "type": "geometry", "temporal": True}])


def test_a_json_property_cannot_be_temporal() -> None:
    with pytest.raises(InvalidPropertyError, match="'json' cannot be temporal"):
        validate_properties([{"name": "route", "type": "json", "temporal": True}])


def test_a_json_property_is_a_declarable_type() -> None:
    validate_properties([{"name": "route", "type": "json", "temporal": False}])


def test_lat_lon_binding_can_be_temporal() -> None:
    config = {"kind": "lat_lon", "lat_property": "lat", "lon_property": "lon", "temporal": True}
    validate_geo_binding(config, properties=COORDS)
    binding = geo_binding_from_config(config)
    assert binding is not None and binding.temporal is True
    flat = geo_binding_from_config({**config, "temporal": False})
    assert flat is not None and flat.temporal is False
    # Structural difference: turning it on is a material binding change.
    assert binding != flat


def test_geometry_binding_cannot_be_temporal() -> None:
    with pytest.raises(InvalidPropertyError, match="only supported for kind 'lat_lon'"):
        validate_geo_binding(
            {"kind": "wkt", "geometry_property": "footprint", "temporal": True},
            properties=COORDS,
        )


def test_geo_temporal_must_be_a_boolean() -> None:
    with pytest.raises(InvalidPropertyError, match="temporal must be true or false"):
        validate_geo_binding(
            {"kind": "lat_lon", "lat_property": "lat", "lon_property": "lon", "temporal": "on"},
            properties=COORDS,
        )


def test_time_binding_cannot_name_a_temporal_property() -> None:
    properties = [
        {"name": "opened", "type": "date", "temporal": True},
        {"name": "closed", "type": "date"},
    ]
    with pytest.raises(InvalidPropertyError, match="'opened', which is temporal"):
        validate_time_binding({"valid_from_property": "opened"}, properties=properties)
    validate_time_binding({"valid_to_property": "closed"}, properties=properties)
