"""Attaching bundled boundary polygons to a type's entities, against the database."""

from __future__ import annotations

import pytest
from sqlmodel import Session, col, select

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_geo_positions import EntityGeoPosition
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.projects.projects import Project
from backend.modules.ontology.entity_profiles.service import update_entity_profile_overrides
from backend.modules.ontology.geo.region_geometry import (
    RegionGeometryError,
    attach_region_geometry,
)

pytestmark = pytest.mark.integration


def _country_type(
    db_session: Session, project: Project, **overrides: object
) -> EntityTypeDefinition:
    fields: dict[str, object] = {
        "tenant_id": project.tenant_id,
        "project_id": project.id,
        "name": "country",
        "display_name": "Country",
        "properties": [{"name": "iso3", "type": "string"}],
        **overrides,
    }
    definition = EntityTypeDefinition(**fields)
    db_session.add(definition)
    db_session.commit()
    return definition


def _country(db_session: Session, project: Project, name: str, **props: object) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="country",
        canonical_name=name,
        properties=dict(props),
    )
    db_session.add(entity)
    db_session.commit()
    return entity


def test_polygons_land_on_matched_entities_and_the_type_gains_its_binding(
    db_session: Session, project: Project
) -> None:
    definition = _country_type(db_session, project)
    france = _country(db_session, project, "France")
    _country(db_session, project, "Atlantis")
    dry = attach_region_geometry(
        db_session, project=project, kind="country", entity_type="country", dry_run=True
    )
    assert dry.matched == 1 and dry.updated == 0 and "France" not in dry.unmatched_regions
    db_session.refresh(france)
    assert "geometry" not in (france.properties or {})

    report = attach_region_geometry(
        db_session, project=project, kind="country", entity_type="country"
    )
    db_session.commit()
    assert (report.matched, report.updated, report.binding_declared) == (1, 1, True)
    assert report.entities_without_region == 1
    db_session.refresh(france)
    db_session.refresh(definition)
    assert france.properties["geometry"]["type"] in {"Polygon", "MultiPolygon"}
    assert definition.geo_binding == {"kind": "geojson", "geometry_property": "geometry"}
    assert any(p["name"] == "geometry" and p["type"] == "geometry" for p in definition.properties)
    placement = db_session.exec(
        select(EntityGeoPosition).where(col(EntityGeoPosition.entity_id) == france.id)
    ).first()
    assert placement is not None and placement.geometry_wkt and placement.lat is not None


def test_a_boundary_a_person_drew_by_hand_is_kept(db_session: Session, project: Project) -> None:
    _country_type(db_session, project)
    drawn = {"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 0]]]}
    france = _country(db_session, project, "France")
    update_entity_profile_overrides(
        db_session, france, authority="system", actor_id=None, properties={"geometry": drawn}
    )
    db_session.commit()

    report = attach_region_geometry(
        db_session, project=project, kind="country", entity_type="country"
    )
    db_session.commit()

    assert (report.matched, report.updated, report.hand_edits_kept) == (1, 0, 1)
    db_session.refresh(france)
    assert france.properties["geometry"] == drawn


def test_matching_by_code_and_the_refusals(db_session: Session, project: Project) -> None:
    _country_type(db_session, project)
    zimbabwe = _country(db_session, project, "Republic of Zimbabwe", iso3="zwe")
    report = attach_region_geometry(
        db_session,
        project=project,
        kind="country",
        entity_type="country",
        match_by="code",
        code_property="iso3",
    )
    db_session.commit()
    db_session.refresh(zimbabwe)
    assert report.updated == 1 and "geometry" in zimbabwe.properties
    with pytest.raises(RegionGeometryError, match="code_property"):
        attach_region_geometry(
            db_session, project=project, kind="country", entity_type="country", match_by="code"
        )
    with pytest.raises(RegionGeometryError, match="not defined"):
        attach_region_geometry(db_session, project=project, kind="country", entity_type="planet")
    with pytest.raises(RegionGeometryError, match="unknown region"):
        attach_region_geometry(db_session, project=project, kind="galaxy", entity_type="country")


def test_a_population_above_the_cap_is_refused_before_any_read(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.modules.ontology.geo import region_geometry

    _country_type(db_session, project)
    _country(db_session, project, "France")
    _country(db_session, project, "Spain")
    monkeypatch.setattr(region_geometry, "ENTITY_CAP", 1)
    with pytest.raises(RegionGeometryError, match="at most 1"):
        attach_region_geometry(
            db_session, project=project, kind="country", entity_type="country", dry_run=True
        )


def test_a_point_bound_type_switches_to_the_polygon_binding(
    db_session: Session, project: Project
) -> None:
    definition = _country_type(
        db_session,
        project,
        geo_binding={"kind": "lat_lon", "lat_property": "lat", "lon_property": "lon"},
    )
    definition.properties = [
        *definition.properties,
        {"name": "lat", "type": "number"},
        {"name": "lon", "type": "number"},
        {"name": "geometry", "type": "geometry"},
    ]
    db_session.add(definition)
    db_session.commit()
    spain = _country(db_session, project, "Spain", lat=40.4, lon=-3.7)
    report = attach_region_geometry(
        db_session, project=project, kind="country", entity_type="country"
    )
    db_session.commit()
    db_session.refresh(definition)
    db_session.refresh(spain)
    assert report.updated == 1 and report.binding_declared is True
    assert definition.geo_binding == {"kind": "geojson", "geometry_property": "geometry"}
    assert {p["name"] for p in definition.properties} >= {"lat", "lon", "geometry"}
    assert spain.properties["geometry"]["type"] in {"Polygon", "MultiPolygon"}


def test_a_type_bound_to_another_geometry_property_is_refused(
    db_session: Session, project: Project
) -> None:
    _country_type(
        db_session,
        project,
        properties=[{"name": "outline", "type": "geometry"}],
        geo_binding={"kind": "geojson", "geometry_property": "outline"},
    )
    _country(db_session, project, "Spain")
    with pytest.raises(RegionGeometryError, match="already bound to 'outline'"):
        attach_region_geometry(db_session, project=project, kind="country", entity_type="country")
