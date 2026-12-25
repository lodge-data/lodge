from __future__ import annotations

import uuid

from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.core.ontology.registry.core import create_entity
from backend.models.knowledge.spatial_transform_reviews import SpatialFrameTransformReview
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.ontology.projection.contract import (
    complete_projection_run,
    start_projection_run,
)
from backend.modules.ontology.spatial.placements import place_entity
from backend.tests.integration.network.test_spatial_placements import _ready_room_model


def _camera_placement(session: Session, project: Project):
    room, model = _ready_room_model(session, project)
    source_id = uuid.uuid4()
    run, envelope = start_projection_run(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.ENTITY,
        source_asset_id=source_id,
        trigger_kind="test",
        projector_id="camera_review_fixture",
        write_scope=f"camera-review:{source_id}",
    )
    camera = create_entity(
        session,
        project.id,
        "camera",
        "Payload camera",
        projection_envelope=envelope,
    )
    transform = place_entity(
        session,
        model=model,
        entity=camera,
        x_m=0.2,
        y_m=0.0,
        z_m=0.7,
        observed_at=None,
        dimensions_m=(0.1634, 0.0367, 0.0318),
        projection_envelope=envelope,
    )
    complete_projection_run(session, run)
    session.commit()
    return model, camera, transform


def test_transform_review_requires_identified_evidence(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    model, _camera, transform = _camera_placement(db_session, project)

    response = admin_client.post(
        f"/api/network/site-models/{model.id}/frame-transforms/{transform.id}/reviews",
        json={
            "request_id": str(uuid.uuid4()),
            "decision": "request_revision",
            "rationale": "A calibrated mount transform is required.",
            "evidence": [{"kind": "measurement", "summary": "No calibration was supplied."}],
        },
    )

    assert response.status_code == 422
    assert db_session.exec(select(SpatialFrameTransformReview)).all() == []


def test_transform_review_is_idempotent_and_controls_placement_assurance(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    model, camera, transform = _camera_placement(db_session, project)
    request_id = uuid.uuid4()
    body = {
        "request_id": str(request_id),
        "decision": "request_revision",
        "rationale": "A surveyed mount transform and calibration report are required.",
        "evidence": [
            {
                "kind": "measurement",
                "summary": "Only nominal vendor dimensions and an approximate pose are available.",
                "locator": {"fields": ["dimensions_m", "position_m"]},
            }
        ],
    }

    created = admin_client.post(
        f"/api/network/site-models/{model.id}/frame-transforms/{transform.id}/reviews",
        json=body,
    )
    retry = admin_client.post(
        f"/api/network/site-models/{model.id}/frame-transforms/{transform.id}/reviews",
        json=body,
    )
    placements = admin_client.get(f"/api/network/site-models/{model.id}/placements")
    history = admin_client.get(
        f"/api/network/site-models/{model.id}/frame-transforms/{transform.id}/reviews"
    )

    assert created.status_code == 200, created.text
    assert retry.status_code == 200, retry.text
    assert created.json()["created"] is True
    assert retry.json()["created"] is False
    assert created.json()["review"]["id"] == retry.json()["review"]["id"]
    assert history.status_code == 200, history.text
    assert len(history.json()["reviews"]) == 1
    assert history.json()["has_more"] is False
    assert history.json()["next_offset"] is None
    assert placements.status_code == 200, placements.text
    placement = next(
        row for row in placements.json()["placements"] if row["entity_id"] == str(camera.id)
    )
    assert placement["assurance"]["placement_review_status"] == "proposed"
    assert placement["placement_review"]["decision"] == "request_revision"
    assert placement["placement_review"]["rationale"] == body["rationale"]
    db_session.refresh(transform)
    assert transform.review_status == "accepted"


def test_transform_review_request_id_cannot_be_reused_with_changed_content(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    model, _camera, transform = _camera_placement(db_session, project)
    request_id = str(uuid.uuid4())
    evidence = [
        {
            "kind": "measurement",
            "summary": "Mount location was checked against the installation drawing.",
            "source_uri": "urn:test:installation-drawing:1",
        }
    ]
    first = admin_client.post(
        f"/api/network/site-models/{model.id}/frame-transforms/{transform.id}/reviews",
        json={
            "request_id": request_id,
            "decision": "accept",
            "rationale": "The placement agrees with the installation drawing.",
            "evidence": evidence,
        },
    )
    conflict = admin_client.post(
        f"/api/network/site-models/{model.id}/frame-transforms/{transform.id}/reviews",
        json={
            "request_id": request_id,
            "decision": "reject",
            "rationale": "Changed retry content must not overwrite the decision.",
            "evidence": evidence,
        },
    )

    assert first.status_code == 200, first.text
    assert conflict.status_code == 409
    assert conflict.json()["detail"] == "request_id was already used with different review content"
