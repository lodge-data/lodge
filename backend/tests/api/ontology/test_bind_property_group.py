"""bind-property upgrades a raw property key corpus-wide with zero LLM spend."""

from __future__ import annotations

import uuid

from fastapi.testclient import TestClient
from sqlmodel import Session, col, select

from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.ontology_property_definitions import OntologyPropertyDefinition
from backend.models.knowledge.ontology_property_values import (
    PROPERTY_VALUE_TARGET_RELATIONSHIP,
    OntologyPropertyValue,
)
from backend.models.knowledge.ontology_resolution_observations import (
    RESOLUTION_RESOLVED,
    OntologyRawObservation,
)
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind


def _park_property(
    db_session: Session, project: Project, *, raw_key: str
) -> OntologyRawObservation:
    observation = OntologyRawObservation(
        tenant_id=project.tenant_id,
        project_id=project.id,
        observation_kind="entity_property",
        raw_name=raw_key,
        normalized_name=raw_key,
        raw_value={"value": "Wisconsin"},
        context="parish page",
        source_asset_kind=AssetKind.DOCUMENT,
        source_asset_id=uuid.uuid4(),
    )
    db_session.add(observation)
    return observation


def test_bind_property_migrates_jsonb_and_syncs_typed_rows(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    entity = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="parish",
        canonical_name="St. James",
        aliases=["St. James"],
        properties={"located_state": "WI"},
        mention_count=1,
        context_summary="",
    )
    keeper = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="parish",
        canonical_name="St. Paul",
        aliases=["St. Paul"],
        # Already carries the canonical key: the raw duplicate must drop,
        # the existing canonical value must win.
        properties={"located_state": "MN", "state": "MN-CANON"},
        mention_count=1,
        context_summary="",
    )
    db_session.add(entity)
    db_session.add(keeper)
    observation = _park_property(db_session, project, raw_key="located_state")
    db_session.commit()

    response = admin_client.post(
        "/api/admin/ontology/raw-observations/bind-property",
        json={
            "project_id": str(project.id),
            "observation_kind": "entity_property",
            "normalized_name": "located_state",
            "canonical_name": "state",
            "value_type": "string",
        },
    )
    assert response.status_code == 200, response.text
    from backend.modules.asset_graph.assets.network_graph_projection import (
        latest_network_projection_execution,
    )

    queued = latest_network_projection_execution(
        db_session, project_id=project.id, tenant_id=project.tenant_id
    )
    assert queued is not None and queued.status == "queued"

    body = response.json()
    assert body["entities_migrated"] == 2
    assert body["observations_resolved"] == 1

    db_session.expire_all()
    migrated = db_session.get(Entity, entity.id)
    assert migrated is not None
    assert migrated.properties == {"state": "WI"}
    kept = db_session.get(Entity, keeper.id)
    assert kept is not None
    assert kept.properties == {"state": "MN-CANON"}

    definition = db_session.exec(
        select(OntologyPropertyDefinition).where(
            col(OntologyPropertyDefinition.project_id) == project.id,
            col(OntologyPropertyDefinition.name) == "state",
        )
    ).one()
    assert "located_state" in (definition.aliases or [])

    typed = db_session.exec(
        select(OntologyPropertyValue).where(
            col(OntologyPropertyValue.entity_id) == entity.id,
            col(OntologyPropertyValue.property_name) == "state",
        )
    ).one()
    assert typed.value_text == "WI"

    db_session.refresh(observation)
    assert observation.resolution_status == RESOLUTION_RESOLVED
    assert observation.canonical_property_name == "state"


def test_bind_relationship_property_migrates_edge_and_syncs_typed_rows(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    """Binding a relationship_property key upgrades edge qualifiers, not just
    entity attributes: the raw key on entity_relationships.properties migrates
    to the canonical key and typed rows keyed by relationship_id are synced."""
    source = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="person",
        canonical_name="Fr. John",
        aliases=["Fr. John"],
        properties={},
        mention_count=1,
        context_summary="",
    )
    target = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="organization",
        canonical_name="St. James",
        aliases=["St. James"],
        properties={},
        mention_count=1,
        context_summary="",
    )
    db_session.add(source)
    db_session.add(target)
    db_session.flush()
    edge = EntityRelationship(
        project_id=project.id,
        tenant_id=project.tenant_id,
        from_entity_id=source.id,
        to_entity_id=target.id,
        relationship_type="leads",
        properties={"start_yr": "2019"},
    )
    db_session.add(edge)
    observation = _park_property(db_session, project, raw_key="start_yr")
    observation.observation_kind = "relationship_property"
    db_session.commit()

    response = admin_client.post(
        "/api/admin/ontology/raw-observations/bind-property",
        json={
            "project_id": str(project.id),
            "observation_kind": "relationship_property",
            "normalized_name": "start_yr",
            "canonical_name": "start_year",
            "value_type": "number",
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["entities_migrated"] == 1
    assert body["typed_rows_synced"] >= 1

    db_session.expire_all()
    migrated = db_session.get(EntityRelationship, edge.id)
    assert migrated is not None
    assert migrated.properties == {"start_year": "2019"}

    typed = db_session.exec(
        select(OntologyPropertyValue).where(
            col(OntologyPropertyValue.relationship_id) == edge.id,
            col(OntologyPropertyValue.property_name) == "start_year",
        )
    ).one()
    assert typed.target_kind == PROPERTY_VALUE_TARGET_RELATIONSHIP
    assert typed.value_number == 2019


def test_bind_property_rejects_unknown_kind_and_value_type(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    base = {
        "project_id": str(project.id),
        "normalized_name": "located_state",
        "canonical_name": "state",
    }
    response = admin_client.post(
        "/api/admin/ontology/raw-observations/bind-property",
        json={**base, "observation_kind": "entity_type"},
    )
    assert response.status_code == 422
    response = admin_client.post(
        "/api/admin/ontology/raw-observations/bind-property",
        json={
            **base,
            "observation_kind": "entity_property",
            "value_type": "vibes",
        },
    )
    assert response.status_code == 422
