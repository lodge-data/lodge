"""API coverage for ontology graph fact proposal review."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.ontology.registry.core import create_entity
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.ontology.projection.contract import start_projection_run

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def _entities(session: Session, project: Project):
    _run, envelope = start_projection_run(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.DATATABLE,
        source_asset_id=project.id,
        source_locator={"row_key": "row-1", "identity": {"id": "A1"}},
        trigger_kind="test",
        projector_id="api_test_projector",
        write_scope=f"api_test:{project.id}",
    )
    source = create_entity(
        session,
        project.id,
        "person",
        "Ada",
        projection_envelope=envelope,
    )
    target = create_entity(
        session,
        project.id,
        "organization",
        "Lovelace Lab",
        projection_envelope=envelope,
    )
    session.commit()
    session.refresh(source)
    session.refresh(target)
    return source, target


def test_fact_proposal_api_requires_admin(user_client: TestClient) -> None:
    response = user_client.get("/api/admin/ontology/fact-proposals")

    assert response.status_code == 403


def test_admin_accepts_relationship_proposal_and_entity_reads_review_metadata(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    source, target = _entities(db_session, project)

    create = admin_client.post(
        "/api/admin/ontology/fact-proposals",
        json={
            "project_id": str(project.id),
            "fact_kind": "relationship",
            "title": "Ada works at Lovelace Lab",
            "from_entity_id": str(source.id),
            "to_entity_id": str(target.id),
            "relationship_type": "works_at",
            "proposed_payload": {"properties": {"role": "researcher"}},
            "confidence": 0.91,
        },
    )
    assert create.status_code == 201, create.text
    proposal = create.json()["proposal"]
    assert proposal["status"] == "proposed"
    assert proposal["source"]["asset_kind"] == AssetKind.ENTITY.value
    assert proposal["source"]["asset_id"] == str(source.id)
    assert proposal["projector_id"] == "manual_graph_fact_assertion"
    assert proposal["write_scope"].startswith("manual_graph_fact_assertion:proposal:")

    accept = admin_client.post(
        f"/api/admin/ontology/fact-proposals/{proposal['id']}/accept",
        json={"note": "verified"},
    )
    assert accept.status_code == 200, accept.text
    accepted = accept.json()
    assert accepted["status"] == "accepted"
    assert accepted["relationship_id"] is not None

    entity = admin_client.get(f"/api/ontology/entities/{source.id}")
    assert entity.status_code == 200, entity.text
    relationships = entity.json()["relationships"]
    assert len(relationships) == 1
    assert relationships[0]["id"] == accepted["relationship_id"]
    assert relationships[0]["review_status"] == "accepted"
    assert relationships[0]["confidence"] == 0.91

    detail = admin_client.get(f"/api/ontology/relationships/{accepted['relationship_id']}")
    assert detail.status_code == 200, detail.text
    detail_body = detail.json()
    assert detail_body["projection"]["review_status"] == "accepted"
    assert detail_body["review_summary"]["proposal_count"] == 1
    assert detail_body["contributions"][0]["review_status"] == "accepted"
    assert detail_body["proposals"][0]["status"] == "accepted"
    assert "proposed_payload" not in detail_body["proposals"][0]
    assert "decision_note" not in detail_body["proposals"][0]

    repair = admin_client.post(
        f"/api/admin/ontology/fact-proposals/{proposal['id']}/repair",
        json={"note": "The inferred relationship was incorrect."},
    )
    assert repair.status_code == 200, repair.text
    assert repair.json()["status"] == "rejected"
    assert repair.json()["review_policy"]["resolution_disposition"] == "corrected"

    repaired_entity = admin_client.get(f"/api/ontology/entities/{source.id}")
    assert repaired_entity.status_code == 200, repaired_entity.text
    assert repaired_entity.json()["relationships"] == []


def test_public_profile_proposal_can_manual_assert(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    source, _target = _entities(db_session, project)

    response = admin_client.post(
        f"/api/ontology/entities/{source.id}/profile/proposals",
        json={
            "property_name": "risk_tier",
            "proposed_value": "high",
            "assert_now": True,
            "confidence": 1,
        },
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["proposal"]["status"] == "manual_asserted"
    assert "source" not in body["proposal"]
    assert "projection_run_id" not in body["proposal"]
    assert "write_scope" not in body["proposal"]
    assert "decision_note" not in body["proposal"]
    assert "review_policy" not in body["proposal"]

    entity = admin_client.get(f"/api/ontology/entities/{source.id}")
    assert entity.status_code == 200, entity.text
    assert entity.json()["profile"]["properties"]["risk_tier"] == "high"
