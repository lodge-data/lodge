"""Spatial-proximity linking end to end: declared on the relationship type,
edges written through the projection contract with the distance on them,
nothing written twice, and a database without PostGIS says so."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlmodel import Session, col, select

from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.projects.projects import Project
from backend.modules.ontology import create_type_definition
from backend.modules.ontology.inferred_relationships.candidates import enabled_relationship_types
from backend.modules.ontology.proximity.spatial_proximity import (
    link_project_spatial_proximity,
    spatial_proximity_projects,
    spatial_proximity_relationship_types,
)
from backend.modules.ontology.relationship_types import create_relationship_type

NOW = datetime(2026, 9, 19, 12, 0, tzinfo=timezone.utc)


def _entity(session: Session, project: Project, entity_type: str, name: str, **props) -> Entity:
    row = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type=entity_type,
        canonical_name=name,
        properties=props,
        valid_from=NOW - timedelta(hours=1) if entity_type == "natural_hazard" else None,
    )
    session.add(row)
    session.flush()
    return row


def _declare(session: Session, project: Project) -> None:
    for name in ("natural_hazard", "route_chokepoint"):
        create_type_definition(
            session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            name=name,
            display_name=name,
            properties=[
                {"name": "lat", "type": "number", "temporal": False},
                {"name": "lon", "type": "number", "temporal": False},
            ],
            geo_binding={"kind": "lat_lon", "lat_property": "lat", "lon_property": "lon"},
        )
    create_relationship_type(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="hazard_threatens_chokepoint",
        display_name="Threatens",
        from_entity_type="natural_hazard",
        to_entity_type="route_chokepoint",
        cardinality="many_to_many",
        inference_enabled=True,
        inference_policy={
            "mode": "spatial_proximity",
            "radius_km": 300,
            # A magnitude floor that still admits hazards that carry none.
            "from_entity_filters": {"magnitude": {"min": 4, "allow_missing": True}},
        },
    )
    session.commit()


def _edges(session: Session, project: Project) -> list[EntityRelationship]:
    return list(
        session.exec(
            select(EntityRelationship)
            .where(col(EntityRelationship.project_id) == project.id)
            .where(col(EntityRelationship.relationship_type) == "hazard_threatens_chokepoint")
        ).all()
    )


def test_links_each_source_to_the_targets_within_reach_once(
    db_session: Session, project: Project
) -> None:
    _declare(db_session, project)
    hormuz = _entity(
        db_session, project, "route_chokepoint", "Strait of Hormuz", lat=26.5, lon=56.25
    )
    _entity(db_session, project, "route_chokepoint", "Bering Strait", lat=65.8, lon=-169.0)
    storm = _entity(db_session, project, "natural_hazard", "Dust storm", lat=27.0, lon=56.5)
    _entity(db_session, project, "natural_hazard", "Typhoon", lat=22.0, lon=120.0)
    # Beside the strait but below the floor: never linked.
    _entity(
        db_session, project, "natural_hazard", "M 0.7 tremor", lat=26.6, lon=56.3, magnitude=0.7
    )
    db_session.commit()

    assert spatial_proximity_projects(db_session) == [(project.id, project.tenant_id)]
    assert [
        row.name
        for row in spatial_proximity_relationship_types(
            db_session, project_id=project.id, tenant_id=project.tenant_id
        )
    ] == ["hazard_threatens_chokepoint"]
    # Never offered to the model-backed stage.
    assert (
        enabled_relationship_types(db_session, project_id=project.id, tenant_id=project.tenant_id)
        == []
    )

    summaries = link_project_spatial_proximity(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        since=NOW - timedelta(days=2),
    )
    db_session.commit()
    assert len(summaries) == 1
    summary = summaries[0]
    assert summary.sources_scanned == 3
    assert summary.details["sources_filtered_out"] == 1
    if summary.details.get("unavailable"):
        # No PostGIS on this database: nothing written, nothing raised.
        assert _edges(db_session, project) == []
        return
    edges = _edges(db_session, project)
    assert [(edge.from_entity_id, edge.to_entity_id) for edge in edges] == [(storm.id, hormuz.id)]
    assert 0 < float(edges[0].properties["distance_km"]) < 100
    assert edges[0].properties["radius_km"] == 300.0
    assert edges[0].valid_from == storm.valid_from
    assert summary.edges_created == 1 and summary.sources_with_neighbours == 1

    again = link_project_spatial_proximity(
        db_session, project_id=project.id, tenant_id=project.tenant_id, since=None
    )[0]
    db_session.commit()
    assert (again.edges_created, again.edges_existing) == (0, 1)
    assert len(_edges(db_session, project)) == 1


def test_a_type_without_a_place_writes_nothing_and_says_which(
    db_session: Session, project: Project
) -> None:
    create_type_definition(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="advisory",
        display_name="advisory",
        properties=[{"name": "title", "type": "string", "temporal": False}],
    )
    create_type_definition(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="port",
        display_name="port",
        properties=[
            {"name": "lat", "type": "number", "temporal": False},
            {"name": "lon", "type": "number", "temporal": False},
        ],
        geo_binding={"kind": "lat_lon", "lat_property": "lat", "lon_property": "lon"},
    )
    create_relationship_type(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="advisory_concerns_port",
        display_name="Concerns",
        from_entity_type="advisory",
        to_entity_type="port",
        cardinality="many_to_many",
        inference_enabled=True,
        inference_policy={"mode": "spatial_proximity", "radius_km": 50},
    )
    db_session.commit()
    summary = link_project_spatial_proximity(
        db_session, project_id=project.id, tenant_id=project.tenant_id, since=None
    )[0]
    assert summary.details["unplaced_type"] == "advisory"
    assert summary.edges_created == 0
