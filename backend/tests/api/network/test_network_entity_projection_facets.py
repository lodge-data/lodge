"""Projection-backed network entity neighbor and facet route coverage."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.middleware.tenant_context import tenant_scope
from backend.core.network.projections import materialize_network_graph_projection
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.ontology_property_definitions import OntologyPropertyDefinition
from backend.models.projects.projects import Project
from backend.modules.ontology.property_values.service import (
    property_definitions_for_project,
    sync_entity_property_values,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def test_network_neighbors_use_fresh_projection_without_live_analysis(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source, target = _add_linked_entities(db_session, project)
    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    db_session.commit()

    def fail_live_analysis(*_args, **_kwargs):
        raise AssertionError("neighbors should use projection rows")

    monkeypatch.setattr(
        "backend.core.network.graph.analysis.get_neighbor_type_counts",
        fail_live_analysis,
    )

    response = admin_client.get(
        f"/api/network/neighbors/{source.id}?project_id={project.id}"
        "&include_entities=true&entity_limit=25"
    )
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["relationship_types"] == {"works_at": 1}
    assert body["total"] == 1
    assert body["source"] == "network_graph_projection"
    assert body["neighbors"]["entity_ids"] == [str(target.id)]
    assert body["neighbors"]["returned"] == 1
    assert body["neighbors"]["has_more"] is False
    assert body["graph_projection"]["status"] == "fresh"
    assert body["graph_projection"]["id"] == str(projection.id)


def test_network_property_facets_use_fresh_projection_without_live_analysis(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _add_projected_facet_entities(db_session, project)
    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    db_session.commit()

    def fail_live_analysis(*_args, **_kwargs):
        raise AssertionError("facets should use projection rows")

    monkeypatch.setattr(
        "backend.core.network.graph.analysis.get_property_facets",
        fail_live_analysis,
    )

    response = admin_client.get(
        f"/api/network/property-facets?project_id={project.id}&entity_type=organization"
    )
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["facets"] == [
        {
            "key": "country",
            "kind": "multi",
            "values": [
                {"value": "US", "count": 2},
                {"value": "UK", "count": 1},
            ],
        },
        {"key": "enrollment", "kind": "range", "min": 300.0, "max": 1200.0},
        {"key": "founded", "kind": "daterange", "min": "1885-01-01", "max": "1920-05-01"},
        {
            "key": "tier",
            "kind": "multi",
            "values": [{"value": "academic", "count": 3}],
        },
        {
            "key": "unique",
            "kind": "multi",
            "values": [
                {"value": "one", "count": 1},
                {"value": "three", "count": 1},
                {"value": "two", "count": 1},
            ],
        },
    ]
    assert body["graph_projection"]["status"] == "fresh"
    assert body["graph_projection"]["id"] == str(projection.id)


def test_stale_network_neighbors_blocks_live_analysis_fallback(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source, _target = _add_linked_entities(db_session, project)
    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    db_session.commit()
    _add_stale_entity(db_session, project)

    def fail_live_analysis(*_args, **_kwargs):
        raise AssertionError("neighbors should not use live analysis")

    monkeypatch.setattr(
        "backend.core.network.graph.analysis.get_neighbor_type_counts",
        fail_live_analysis,
    )

    response = admin_client.get(f"/api/network/neighbors/{source.id}?project_id={project.id}")
    assert response.status_code == 409, response.text
    detail = response.json()["detail"]

    assert detail["message"] == "network neighbors require a fresh graph projection"
    meta = detail["graph_projection"]
    assert meta["status"] == "stale"
    assert meta["id"] == str(projection.id)
    assert meta["current_signature"] == meta["signature"]
    assert meta["queued_recompute"] is True


def test_stale_network_property_facets_blocks_live_analysis_fallback(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _add_linked_entities(db_session, project)
    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    db_session.commit()
    _add_stale_entity(db_session, project)

    def fail_live_analysis(*_args, **_kwargs):
        raise AssertionError("facets should not use live analysis")

    monkeypatch.setattr(
        "backend.core.network.graph.analysis.get_property_facets",
        fail_live_analysis,
    )

    response = admin_client.get(f"/api/network/property-facets?project_id={project.id}")
    assert response.status_code == 409, response.text
    detail = response.json()["detail"]

    assert detail["message"] == "network property facets require a fresh graph projection"
    meta = detail["graph_projection"]
    assert meta["status"] == "stale"
    assert meta["id"] == str(projection.id)
    assert meta["current_signature"] == meta["signature"]
    assert meta["queued_recompute"] is True


def _add_linked_entities(db_session: Session, project: Project) -> tuple[Entity, Entity]:
    source = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Ada",
        mention_count=3,
        properties={"country": "US"},
    )
    target = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name="Lovelace Lab",
        mention_count=2,
        properties={"country": "UK"},
    )
    db_session.add(source)
    db_session.add(target)
    db_session.add(
        EntityRelationship(
            tenant_id=project.tenant_id,
            project_id=project.id,
            from_entity_id=source.id,
            to_entity_id=target.id,
            relationship_type="works_at",
            properties={"role": "researcher"},
        )
    )
    db_session.commit()
    return source, target


def _add_projected_facet_entities(db_session: Session, project: Project) -> None:
    for name, value_type in (
        ("country", "string"),
        ("tier", "string"),
        ("unique", "string"),
        ("enrollment", "number"),
        ("founded", "date"),
    ):
        db_session.add(
            OntologyPropertyDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name=name,
                value_type=value_type,
            )
        )
    db_session.commit()
    organizations = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="organization",
            canonical_name="Lovelace Lab",
            mention_count=3,
            properties={
                "country": "US",
                "tier": "academic",
                "unique": "one",
                "enrollment": "1,200 students",
                "founded": "1885",
            },
        ),
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="organization",
            canonical_name="Analytical Engine Institute",
            mention_count=2,
            properties={
                "country": "UK",
                "tier": "academic",
                "unique": "two",
                "enrollment": "300",
                "founded": "1920-05-01",
            },
        ),
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="organization",
            canonical_name="Difference Engine Center",
            mention_count=2,
            properties={"country": "US", "tier": "academic", "unique": "three"},
        ),
    ]
    person = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Ada",
        mention_count=1,
        properties={"country": "UK", "tier": "individual", "unique": "four"},
    )
    db_session.add_all([*organizations, person])
    for organization in organizations:
        db_session.add(
            EntityRelationship(
                tenant_id=project.tenant_id,
                project_id=project.id,
                from_entity_id=person.id,
                to_entity_id=organization.id,
                relationship_type="affiliated_with",
                properties={},
            )
        )
    db_session.commit()
    definitions = property_definitions_for_project(
        db_session, tenant_id=project.tenant_id, project_id=project.id
    )
    for entity in [*organizations, person]:
        sync_entity_property_values(db_session, entity, definitions_by_name=definitions)
    db_session.commit()


def _add_stale_entity(db_session: Session, project: Project) -> None:
    db_session.add(
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="person",
            canonical_name="Grace",
            mention_count=1,
            properties={"country": "US"},
        )
    )
    db_session.commit()


def test_a_restricted_entity_does_not_feed_the_network_property_facets(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user,
) -> None:
    """Aggregate labels and ranges must exclude records the caller cannot read.

    Tenant administrator capabilities do not satisfy a record requirement.
    """
    from backend.tests.support.guest_access import define_dimension, restrict_entity

    _add_projected_facet_entities(db_session, project)

    # Our own entity with a value nothing else in the fixture uses, so the
    # assertion is exact rather than a count comparison.
    restricted = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name="Classified Holdings",
        properties={"country": "ZZ"},
        mention_count=1,
        context_summary="",
    )
    db_session.add(restricted)
    db_session.flush()
    sync_entity_property_values(db_session, restricted)
    db_session.commit()

    keys = define_dimension(db_session, project, "facet", ["staff"])
    restrict_entity(db_session, keys, restricted.id, "staff")
    db_session.commit()

    with tenant_scope(project.tenant_id):
        materialize_network_graph_projection(
            db_session, project_id=project.id, tenant_id=project.tenant_id
        )
    db_session.commit()

    response = admin_client.get(
        f"/api/network/property-facets?project_id={project.id}&entity_type=organization"
    )
    assert response.status_code == 200, response.text

    labels = {
        value["value"]
        for facet in response.json()["facets"]
        if facet["key"] == "country"
        for value in facet.get("values", [])
    }
    assert "ZZ" not in labels, (
        "the classified entity's property value is being served as a facet label"
    )
    # The control: the unclassified rows still produce their facets, so a gate that
    # emptied the pane would not pass.
    assert "US" in labels
