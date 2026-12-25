"""API coverage for manual ontology graph writes."""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import update
from sqlmodel import Session, select

from backend.models.access.users import User
from backend.models.assets.graph_executions import AssetGraphExecution
from backend.models.audit.logs import AuditLog
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.knowledge.ontology_property_provenance import (
    OntologyPropertyProvenance,
)
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project
from backend.modules.ontology.graph_facts.projectors import GRAPH_FACT_MANUAL_PROJECTOR_ID
from backend.modules.permissions.role_lookup import role_id_for_key


def _seed_types(db_session: Session, project: Project) -> None:
    db_session.add_all(
        [
            EntityTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name="church",
                display_name="Church",
                properties=[{"name": "city", "type": "string", "temporal": False}],
            ),
            EntityTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name="priest",
                display_name="Priest",
            ),
            EntityTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name="print",
                display_name="Print",
            ),
            EntityTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name="parish",
                display_name="Parish",
                parent_type="church",
            ),
            EntityTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name="pastor",
                display_name="Pastor",
                parent_type="priest",
            ),
            RelationshipTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name="served_by",
                display_name="Served by",
                from_entity_type="church",
                to_entity_type="priest",
                cardinality="many_to_many",
            ),
        ]
    )
    db_session.commit()


def test_manual_entity_create_uses_project_type_and_projection_boundary(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    _seed_types(db_session, project)

    response = admin_client.post(
        "/api/ontology/entities",
        json={
            "project_id": str(project.id),
            "entity_type": "church",
            "canonical_name": "Saint Mary Parish",
            "context_summary": "Catholic parish in Milwaukee.",
            "properties": {"city": "Milwaukee"},
        },
    )

    assert response.status_code == 201, response.text
    body = response.json()
    entity = db_session.get(Entity, body["id"])
    assert entity is not None
    assert entity.project_id == project.id
    assert entity.entity_type == "church"
    assert entity.properties == {"city": "Milwaukee"}
    run = db_session.scalars(select(OntologyProjectionRun)).one()
    assert run.project_id == project.id
    assert run.projector_id == GRAPH_FACT_MANUAL_PROJECTOR_ID
    assert run.status == "completed"


def _queued_projection_rebuilds(db_session: Session, project: Project) -> list[str]:
    db_session.expire_all()
    return list(
        db_session.scalars(
            select(AssetGraphExecution.source).where(
                AssetGraphExecution.asset_key == "network_graph_projection",
                AssetGraphExecution.partition_key == str(project.id),
            )
        )
    )


def test_manual_graph_writes_queue_the_projection_rebuild(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    """The map draws from a precomputed projection; a manual write must queue
    its rebuild or the new entity never appears there."""

    _seed_types(db_session, project)
    church_id = admin_client.post(
        "/api/ontology/entities",
        json={
            "project_id": str(project.id),
            "entity_type": "church",
            "canonical_name": "Saint Mary Parish",
        },
    ).json()["id"]
    assert _queued_projection_rebuilds(db_session, project) == ["manual_entity_create"]

    priest_id = admin_client.post(
        "/api/ontology/entities",
        json={
            "project_id": str(project.id),
            "entity_type": "priest",
            "canonical_name": "Father Ansel",
        },
    ).json()["id"]
    # A second write coalesces onto the queued rebuild instead of stacking runs.
    assert _queued_projection_rebuilds(db_session, project) == ["manual_entity_create"]

    _finish_queued_rebuilds(db_session, project)
    created = admin_client.post(
        "/api/ontology/relationships",
        json={
            "project_id": str(project.id),
            "from_entity_id": church_id,
            "to_entity_id": priest_id,
            "relationship_type": "served_by",
        },
    )
    assert created.status_code == 201, created.text
    assert "manual_relationship_create" in _queued_projection_rebuilds(db_session, project)

    _finish_queued_rebuilds(db_session, project)
    deleted = admin_client.delete(
        f"/api/ontology/relationships/{created.json()['id']}",
        params={"project_id": str(project.id)},
    )
    assert deleted.status_code == 204, deleted.text
    assert "manual_relationship_delete" in _queued_projection_rebuilds(db_session, project)


def _finish_queued_rebuilds(db_session: Session, project: Project) -> None:
    db_session.execute(
        update(AssetGraphExecution)
        .where(AssetGraphExecution.partition_key == str(project.id))
        .values(status="succeeded")
    )
    db_session.commit()


def test_manual_relationship_create_validates_endpoint_types(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    _seed_types(db_session, project)
    church_id = admin_client.post(
        "/api/ontology/entities",
        json={
            "project_id": str(project.id),
            "entity_type": "church",
            "canonical_name": "Saint Mary Parish",
        },
    ).json()["id"]
    priest_id = admin_client.post(
        "/api/ontology/entities",
        json={
            "project_id": str(project.id),
            "entity_type": "priest",
            "canonical_name": "Father Ansel",
        },
    ).json()["id"]

    response = admin_client.post(
        "/api/ontology/relationships",
        json={
            "project_id": str(project.id),
            "from_entity_id": church_id,
            "to_entity_id": priest_id,
            "relationship_type": "served_by",
            "properties": {"role": "pastor"},
        },
    )

    assert response.status_code == 201, response.text
    relationship = db_session.scalars(select(EntityRelationship)).one()
    assert str(relationship.from_entity_id) == church_id
    assert str(relationship.to_entity_id) == priest_id
    assert relationship.relationship_type == "served_by"
    assert relationship.properties == {"role": "pastor"}
    rejected = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=relationship.from_entity_id,
        to_entity_id=relationship.to_entity_id,
        relationship_type="rejected_test_edge",
        review_status="rejected",
    )
    db_session.add(rejected)
    db_session.commit()

    listed = admin_client.get(
        "/api/ontology/relationships",
        params={"project_id": str(project.id)},
    )
    assert listed.status_code == 200, listed.text
    assert [row["id"] for row in listed.json()] == [str(relationship.id)]

    adjacent = admin_client.get(
        f"/api/ontology/entities/{church_id}/relationships",
        params={"project_id": str(project.id)},
    )
    assert adjacent.status_code == 200, adjacent.text
    assert [row["id"] for row in adjacent.json()["relationships"]] == [str(relationship.id)]

    invalid = admin_client.post(
        "/api/ontology/relationships",
        json={
            "project_id": str(project.id),
            "from_entity_id": priest_id,
            "to_entity_id": church_id,
            "relationship_type": "served_by",
        },
    )
    assert invalid.status_code == 422
    assert "does not match" in invalid.json()["detail"]


def test_manual_relationship_create_accepts_endpoint_subtypes(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    _seed_types(db_session, project)
    parish_id = admin_client.post(
        "/api/ontology/entities",
        json={
            "project_id": str(project.id),
            "entity_type": "parish",
            "canonical_name": "Saint Mary Parish",
        },
    ).json()["id"]
    pastor_id = admin_client.post(
        "/api/ontology/entities",
        json={
            "project_id": str(project.id),
            "entity_type": "pastor",
            "canonical_name": "Father Ansel",
        },
    ).json()["id"]

    response = admin_client.post(
        "/api/ontology/relationships",
        json={
            "project_id": str(project.id),
            "from_entity_id": parish_id,
            "to_entity_id": pastor_id,
            "relationship_type": "served_by",
        },
    )

    assert response.status_code == 201, response.text


def test_relationship_interval_edit_records_projection_provenance_and_audit(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    _seed_types(db_session, project)
    church_id = admin_client.post(
        "/api/ontology/entities",
        json={
            "project_id": str(project.id),
            "entity_type": "church",
            "canonical_name": "Saint Mary Parish",
        },
    ).json()["id"]
    priest_id = admin_client.post(
        "/api/ontology/entities",
        json={
            "project_id": str(project.id),
            "entity_type": "priest",
            "canonical_name": "Father Ansel",
        },
    ).json()["id"]
    relationship_id = admin_client.post(
        "/api/ontology/relationships",
        json={
            "project_id": str(project.id),
            "from_entity_id": church_id,
            "to_entity_id": priest_id,
            "relationship_type": "served_by",
        },
    ).json()["id"]

    response = admin_client.patch(
        f"/api/ontology/relationships/{relationship_id}/valid-interval",
        json={
            "project_id": str(project.id),
            "valid_from": "2024-01-01T00:00:00Z",
            "valid_to": "2025-01-01T00:00:00Z",
        },
    )

    assert response.status_code == 200, response.text
    provenance = list(
        db_session.scalars(
            select(OntologyPropertyProvenance).where(
                OntologyPropertyProvenance.relationship_id == relationship_id
            )
        ).all()
    )
    assert {row.property_name for row in provenance} == {"valid_from", "valid_to"}
    assert {row.review_status for row in provenance} == {"manual_asserted"}
    assert {row.emitter["actor_email"] for row in provenance} == {"admin@test.local"}
    run = db_session.get(OntologyProjectionRun, provenance[0].projection_run_id)
    assert run is not None
    assert run.status == "completed"
    assert run.trigger_kind == "manual_relationship_interval_edit"

    audit = db_session.scalar(
        select(AuditLog)
        .where(AuditLog.event_type == "ontology.relationship.valid_interval_update")
        .where(AuditLog.target_id == relationship_id)
    )
    assert audit is not None
    assert audit.actor_email == "admin@test.local"
    assert audit.details["projection_run_id"] == str(run.id)


def test_manual_entity_create_denies_viewer_role(
    user_client: TestClient,
    db_session: Session,
    project: Project,
    normal_user: User,
) -> None:
    _seed_types(db_session, project)
    db_session.add(
        ProjectMember(
            project_id=project.id,
            user_id=normal_user.id,
            role_id=role_id_for_key(db_session, key="viewer", tenant_id=None),
        )
    )
    db_session.commit()

    response = user_client.post(
        "/api/ontology/entities",
        json={
            "project_id": str(project.id),
            "entity_type": "church",
            "canonical_name": "Saint Mary Parish",
        },
    )

    assert response.status_code in {403, 404}
