from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    STRATUM_WORLD,
    EntityTypeDefinition,
)
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.models.projects.projects import Project

pytestmark = pytest.mark.integration


def test_related_entity_collection_runs_through_operation_api(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    db_session.add_all(
        [
            EntityTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name="parish",
                display_name="Parish",
                stratum=STRATUM_OPERATIONAL,
                operational_config={
                    "enabled": True,
                    "initial_state": "unprofiled",
                    "states": [
                        {"name": "unprofiled", "display_name": "Unprofiled"},
                        {"name": "profiled", "display_name": "Profiled"},
                    ],
                },
            ),
            EntityTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name="person",
                display_name="Person",
                stratum=STRATUM_WORLD,
            ),
            RelationshipTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name="primary_contact_for",
                display_name="Primary contact for",
                from_entity_type="person",
                to_entity_type="parish",
                cardinality="many_to_many",
            ),
        ]
    )
    parish = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="parish",
        canonical_name="St. Example Parish",
        properties={"website": "https://example.org"},
    )
    db_session.add(parish)
    db_session.commit()
    db_session.refresh(parish)

    effect = {
        "kind": "upsert_related_entities",
        "parameter": "contacts",
        "entity_type": "person",
        "identity_field": "email",
        "identity_property": "email",
        "canonical_name_field": "name",
        "required_item_fields": ["role", "source_url", "evidence"],
        "properties": {
            "email": {"item_field": "email"},
            "role": {"item_field": "role"},
            "source_url": {"item_field": "source_url"},
            "evidence": {"item_field": "evidence"},
        },
        "relationship_type": "primary_contact_for",
        "direction": "related_to_target",
        "relationship_properties": {"role": {"item_field": "role"}},
    }
    operation_response = admin_client.post(
        "/api/ontology/operation-types",
        json={
            "project_id": str(project.id),
            "name": "profile_parish_contacts",
            "display_name": "Profile parish contacts",
            "target_entity_type": "parish",
            "parameter_schema": {
                "type": "object",
                "required": ["contacts"],
                "properties": {"contacts": {"type": "array", "minItems": 1}},
            },
            "allowed_source_states": ["unprofiled", "profiled"],
            "resulting_state": "profiled",
            "approval_policy": {"requires_approval": True, "required_role": "editor"},
            "execution_adapter": "noop",
            "effect_schema": {"version": 1, "effects": [effect]},
        },
    )
    assert operation_response.status_code == 201, operation_response.text

    contacts = [
        {
            "name": "Fr. Daniel Ortiz",
            "email": "dortiz@example.org",
            "role": "Pastor",
            "source_url": "https://example.org/staff",
            "evidence": "Official staff page lists the pastor and direct email.",
        },
        {
            "name": "Jordan Lee",
            "email": "jlee@example.org",
            "role": "Principal",
            "source_url": "https://example.org/school/staff",
            "evidence": "Official school page lists the principal and direct email.",
        },
    ]
    run_response = admin_client.post(
        "/api/ontology/operation-runs",
        json={
            "operation_type_id": operation_response.json()["id"],
            "target_entity_id": str(parish.id),
            "parameters": {"contacts": contacts},
            "source_refs": [{"kind": "official_staff_directory"}],
            "proposed_by_kind": "managed_pipeline",
        },
    )
    assert run_response.status_code == 201, run_response.text
    assert run_response.json()["status"] == "pending_approval"

    run_id = run_response.json()["id"]
    approved = admin_client.post(f"/api/ontology/operation-runs/{run_id}/approve")
    assert approved.status_code == 200, approved.text
    executed = admin_client.post(f"/api/ontology/operation-runs/{run_id}/execute")
    assert executed.status_code == 200, executed.text
    applied = executed.json()["result"]["graph_effects"]["applied"][0]
    assert applied["entity_count"] == 2

    people = list(db_session.exec(select(Entity).where(Entity.entity_type == "person")).all())
    relationships = list(db_session.exec(select(EntityRelationship)).all())
    assert {person.properties["email"] for person in people} == {
        "dortiz@example.org",
        "jlee@example.org",
    }
    assert {relationship.to_entity_id for relationship in relationships} == {parish.id}
