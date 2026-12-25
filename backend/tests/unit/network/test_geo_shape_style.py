"""A geometry binding may raise its shapes by a height and colour them by a value."""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from backend.models.knowledge.entity_type_definitions import GEO_BINDING_KEYS
from backend.models.knowledge.geo_shape_style import GEO_SHAPE_STYLE_KEYS
from backend.modules.ontology.entity_types.validation import (
    InvalidPropertyError,
    validate_geo_binding,
)
from backend.modules.ontology.geo.bindings import (
    GeoShapeStyle,
    apply_geo_binding_change,
    geo_binding_from_config,
    rename_geo_binding_property,
)
from backend.modules.ontology.geo.structures import (
    shape_color,
    shape_extrusion,
    structure_payload,
)

PROPERTIES: list[dict[str, Any]] = [
    {"name": "footprint", "type": "geometry"},
    {"name": "height_ft", "type": "number"},
    {"name": "base_ft", "type": "number"},
    {"name": "status", "type": "enum", "enum_values": ["live", "planned"]},
    {"name": "load_mw", "type": "number"},
    {"name": "opened", "type": "date"},
    {"name": "lat", "type": "number"},
    {"name": "lon", "type": "number"},
]
SQUARE = "POLYGON((-77.5 37.1, -77.49 37.1, -77.49 37.11, -77.5 37.11, -77.5 37.1))"


def _shape(**extra: Any) -> dict[str, Any]:
    return {"kind": "wkt", "geometry_property": "footprint", **extra}


def _refused(config: dict[str, Any], *fragments: str) -> None:
    with pytest.raises(InvalidPropertyError) as caught:
        validate_geo_binding(config, properties=PROPERTIES)
    for fragment in fragments:
        assert fragment in str(caught.value)


@pytest.mark.parametrize("kind", ["wkt", "geojson"])
def test_a_full_style_is_accepted_on_both_geometry_kinds(kind: str) -> None:
    assert GEO_SHAPE_STYLE_KEYS <= GEO_BINDING_KEYS[kind]
    validate_geo_binding(
        {
            "kind": kind,
            "geometry_property": "footprint",
            "height_property": "height_ft",
            "base_height_property": "base_ft",
            "height_unit": "ft",
            "color_property": "status",
            "color_scale": "categorical",
        },
        properties=PROPERTIES,
    )


def test_a_point_binding_cannot_be_extruded() -> None:
    _refused(
        {
            "kind": "lat_lon",
            "lat_property": "lat",
            "lon_property": "lon",
            "height_property": "height_ft",
            "height_unit": "m",
        },
        "unknown key",
        "height_property",
    )


def test_height_needs_a_declared_unit() -> None:
    _refused(_shape(height_property="height_ft"), "height_unit", "None")
    _refused(_shape(height_property="height_ft", height_unit="yards"), "yards")


def test_height_must_be_a_declared_number() -> None:
    _refused(_shape(height_property="status", height_unit="m"), "status", "number")
    _refused(_shape(height_property="floors", height_unit="m"), "not a declared property")


def test_base_and_unit_need_a_height() -> None:
    _refused(_shape(base_height_property="base_ft"), "requires", "height_property")
    _refused(_shape(height_unit="m"), "requires", "height_property")


def test_base_must_differ_from_height() -> None:
    _refused(
        _shape(height_property="height_ft", base_height_property="height_ft", height_unit="ft"),
        "different properties",
    )


def test_colour_needs_a_scale_and_a_matching_property_type() -> None:
    _refused(_shape(color_property="status"), "color_scale")
    _refused(_shape(color_scale="numeric"), "requires", "color_property")
    _refused(_shape(color_property="status", color_scale="numeric"), "number")
    _refused(_shape(color_property="opened", color_scale="categorical"), "opened")
    validate_geo_binding(
        _shape(color_property="load_mw", color_scale="numeric"), properties=PROPERTIES
    )
    validate_geo_binding(
        _shape(color_property="load_mw", color_scale="categorical"), properties=PROPERTIES
    )


def test_a_hidden_shape_cannot_be_styled() -> None:
    _refused(
        _shape(draw_shape=False, color_property="status", color_scale="categorical"),
        "draw_shape",
    )


def test_the_stored_style_parses_in_metres() -> None:
    binding = geo_binding_from_config(
        _shape(
            height_property="height_ft",
            base_height_property="base_ft",
            height_unit="ft",
            color_property="status",
            color_scale="categorical",
        )
    )
    assert binding is not None
    assert binding.style == GeoShapeStyle(
        height_property="height_ft",
        base_height_property="base_ft",
        metres_per_unit=0.3048,
        color_property="status",
        color_scale="categorical",
    )
    assert binding.style.property_names == ("height_ft", "base_ft", "status")
    assert geo_binding_from_config(_shape()).style is None  # type: ignore[union-attr]


@pytest.mark.parametrize(
    "restyled",
    [
        _shape(color_property="status", color_scale="categorical"),
        _shape(height_property="height_ft", height_unit="ft"),
        _shape(draw_order=4),
        _shape(draw_shape=False),
    ],
)
def test_presentation_changes_drop_the_cache_but_never_re_place(
    restyled: dict[str, Any],
) -> None:
    """Only the placement key moves entities; a restyle of a large type would
    otherwise be refused outright."""

    plain = geo_binding_from_config(_shape())
    styled = geo_binding_from_config(restyled)
    assert plain is not None and styled is not None
    assert plain.placement_key == styled.placement_key
    session = MagicMock()
    session.info = {"ontology_geo_bindings": {"cached": True}}
    with patch("backend.modules.ontology.geo.writer.place_entities_for_type") as place:
        apply_geo_binding_change(
            session,
            project_id=MagicMock(),
            tenant_id=None,
            entity_type="building",
            previous_binding=_shape(),
            next_binding=restyled,
        )
    place.assert_not_called()
    assert "ontology_geo_bindings" not in session.info


def test_a_new_geometry_property_re_places() -> None:
    session = MagicMock()
    session.info = {}
    with patch("backend.modules.ontology.geo.writer.place_entities_for_type") as place:
        apply_geo_binding_change(
            session,
            project_id=MagicMock(),
            tenant_id=None,
            entity_type="building",
            previous_binding=_shape(),
            next_binding=_shape(geometry_property="outline"),
        )
    place.assert_called_once()


def test_a_property_rename_carries_the_style_with_it() -> None:
    renamed = rename_geo_binding_property(
        _shape(height_property="height_ft", height_unit="ft"),
        old_property="height_ft",
        new_property="roof_ft",
    )
    assert renamed is not None and renamed["height_property"] == "roof_ft"


FEET = GeoShapeStyle(
    height_property="height_ft", base_height_property="base_ft", metres_per_unit=0.3048
)


@pytest.mark.parametrize(
    ("values", "expected"),
    [
        ({"height_ft": 100}, {"height_m": pytest.approx(30.48), "base_m": 0.0}),
        (
            {"height_ft": "50", "base_ft": 10},
            {"height_m": pytest.approx(15.24), "base_m": pytest.approx(3.048)},
        ),
        ({}, None),
        ({"height_ft": 0}, None),
        ({"height_ft": -5}, None),
        ({"height_ft": True}, None),
        ({"height_ft": "tall"}, None),
        ({"height_ft": float("nan")}, None),
        ({"height_ft": 10, "base_ft": 10}, None),
        ({"height_ft": 10, "base_ft": "unknown"}, None),
        ({"height_ft": 10, "base_ft": -1}, None),
    ],
)
def test_only_a_real_height_above_its_base_raises_a_shape(
    values: dict[str, Any], expected: dict[str, float] | None
) -> None:
    assert shape_extrusion(FEET, values) == expected


def test_colour_readings_are_stable_strings_or_finite_numbers() -> None:
    categorical = GeoShapeStyle(color_property="status", color_scale="categorical")
    numeric = GeoShapeStyle(color_property="load", color_scale="numeric")
    assert shape_color(categorical, {"status": " live "})["value"] == "live"  # type: ignore[index]
    assert shape_color(categorical, {"status": 2.0})["value"] == "2"  # type: ignore[index]
    assert shape_color(categorical, {"status": False})["value"] == "false"  # type: ignore[index]
    assert shape_color(categorical, {})["value"] is None  # type: ignore[index]
    assert shape_color(numeric, {"load": "12.5"}) == {
        "property": "load",
        "scale": "numeric",
        "value": 12.5,
    }
    assert shape_color(numeric, {"load": "high"})["value"] is None  # type: ignore[index]
    assert shape_color(None, {"status": "live"}) is None


def test_the_payload_raises_polygons_but_never_lines() -> None:
    binding = geo_binding_from_config(
        _shape(
            height_property="height_ft",
            height_unit="m",
            color_property="status",
            color_scale="categorical",
            draw_order=3,
        )
    )
    facts = {"label": "Hall A", "style_values": {"height_ft": 20, "status": "live"}}
    polygon = structure_payload("e1", "building", facts, SQUARE, binding)
    assert polygon is not None
    assert polygon["extrusion"] == {"height_m": 20.0, "base_m": 0.0}
    assert polygon["color"] == {"property": "status", "scale": "categorical", "value": "live"}
    assert polygon["draw_order"] == 3
    line = structure_payload("e2", "building", facts, "LINESTRING(-77.5 37.1, -77.4 37.2)", binding)
    assert line is not None and line["extrusion"] is None
    unstyled = structure_payload("e3", "geofence", {"label": "Fence"}, SQUARE, None)
    assert unstyled is not None
    assert (unstyled["extrusion"], unstyled["color"], unstyled["draw_order"]) == (None, None, 0)
