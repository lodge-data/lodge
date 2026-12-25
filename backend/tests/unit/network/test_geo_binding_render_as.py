"""A placed type may declare whether it reads as individuals or as density."""

from __future__ import annotations

import pytest

from backend.models.knowledge.entity_type_definitions import (
    GEO_BINDING_KEYS,
    GEO_BINDING_KIND_GEOJSON,
    GEO_BINDING_KIND_LAT_LON,
    GEO_BINDING_KIND_WKT,
    GEO_BINDING_RENDER_AS,
    GEO_BINDING_RENDER_AS_CLUSTER,
    GEO_BINDING_RENDER_AS_POINT,
    GEO_BINDING_RENDER_AS_VALUES,
)
from backend.modules.ontology.entity_types.validation import (
    InvalidPropertyError,
    validate_geo_binding,
)

PROPERTIES = [
    {"name": "lat", "type": "number"},
    {"name": "lon", "type": "number"},
    {"name": "shape", "type": "geometry"},
]


def _lat_lon(**extra: object) -> dict:
    return {
        "kind": GEO_BINDING_KIND_LAT_LON,
        "lat_property": "lat",
        "lon_property": "lon",
        **extra,
    }


@pytest.mark.parametrize("value", GEO_BINDING_RENDER_AS_VALUES)
def test_every_declared_value_is_accepted(value: str) -> None:
    validate_geo_binding(_lat_lon(render_as=value), properties=PROPERTIES)


def test_absent_is_valid_and_means_point() -> None:
    """Absent is the whole installed base. It must stay valid, and the default
    it implies is stated here so a later change to it fails this test rather
    than silently re-rendering every existing map."""

    validate_geo_binding(_lat_lon(), properties=PROPERTIES)
    assert GEO_BINDING_RENDER_AS_VALUES[0] == GEO_BINDING_RENDER_AS_POINT


def test_an_unknown_rendering_is_refused_by_name() -> None:
    with pytest.raises(InvalidPropertyError) as caught:
        validate_geo_binding(_lat_lon(render_as="heatmap"), properties=PROPERTIES)
    assert "render_as" in str(caught.value)
    assert "heatmap" in str(caught.value)


def test_a_typo_is_refused_rather_than_silently_ignored() -> None:
    """The closed key set is the point: ``render_mode`` must fail loudly, not
    leave the type rendering as a point while the operator believes otherwise."""

    with pytest.raises(InvalidPropertyError) as caught:
        validate_geo_binding(_lat_lon(render_mode="cluster"), properties=PROPERTIES)
    assert "render_mode" in str(caught.value)


@pytest.mark.parametrize("kind", [GEO_BINDING_KIND_WKT, GEO_BINDING_KIND_GEOJSON])
@pytest.mark.parametrize("value", GEO_BINDING_RENDER_AS_VALUES)
def test_a_geometry_type_declares_it_too(kind: str, value: str) -> None:
    """A geometry-bound type still draws one mark per entity (the point, or the
    centroid of a shape), and that mark is what clusters. The busiest layers
    in a deployment are GeoJSON points; refusing them the declaration left the
    map unable to say they are density."""

    assert GEO_BINDING_RENDER_AS in GEO_BINDING_KEYS[kind]
    validate_geo_binding(
        {"kind": kind, "geometry_property": "shape", "render_as": value},
        properties=PROPERTIES,
    )


@pytest.mark.parametrize("kind", [GEO_BINDING_KIND_WKT, GEO_BINDING_KIND_GEOJSON])
def test_a_geometry_type_is_held_to_the_same_values(kind: str) -> None:
    with pytest.raises(InvalidPropertyError) as caught:
        validate_geo_binding(
            {"kind": kind, "geometry_property": "shape", "render_as": "heatmap"},
            properties=PROPERTIES,
        )
    assert "heatmap" in str(caught.value)


def test_the_lat_lon_key_set_admits_it() -> None:
    assert GEO_BINDING_RENDER_AS in GEO_BINDING_KEYS[GEO_BINDING_KIND_LAT_LON]
    assert GEO_BINDING_RENDER_AS_CLUSTER in GEO_BINDING_RENDER_AS_VALUES
