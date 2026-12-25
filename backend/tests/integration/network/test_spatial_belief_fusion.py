from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, col, select

from backend.core.ontology.registry.core import create_entity
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.site_models import SiteModelVersion, SpatialFrameTransform
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.ontology.projection.contract import (
    complete_projection_run,
    start_projection_run,
)
from backend.modules.ontology.spatial.placements import (
    SpatialObservation,
    place_entity,
    project_spatial_observations,
)
from backend.modules.ontology.spatial.snapshots import capture_spatial_world_snapshot
from backend.tests.integration.network.test_spatial_placements import _ready_room_model


def test_snapshot_fuses_corroborating_claims_and_rejects_a_spatial_outlier(
    db_session: Session,
    project: Project,
    admin_client: TestClient,
) -> None:
    room, model = _ready_room_model(db_session, project)
    item = _placed_item(db_session, project=project, model=model, name="Observed workpiece")
    before = capture_spatial_world_snapshot(db_session, model=model)

    observed_at = datetime(2026, 8, 24, 1, 0, tzinfo=timezone.utc)
    positions = ((1.0, 0.0, 0.5), (1.02, -0.01, 0.5), (0.99, 0.01, 0.5), (3.0, 0.0, 0.5))
    confidences = (0.9, 0.8, 0.7, 0.99)
    observer_ids = [uuid.uuid4() for _ in positions]
    observations = [
        SpatialObservation(
            entity_id=item.id,
            frame_entity_id=room.id,
            x_m=position[0],
            y_m=position[1],
            z_m=position[2],
            observed_at=observed_at,
            confidence=confidence,
            source_locator={
                "kind": "test_observation",
                "observer_entity_id": str(observer_id),
                "effect_index": index,
            },
        )
        for index, (position, confidence, observer_id) in enumerate(
            zip(positions, confidences, observer_ids, strict=True)
        )
    ]
    assert project_spatial_observations(
        db_session,
        project_id=project.id,
        source_asset_id=uuid.uuid4(),
        source_asset_kind=AssetKind.ONTOLOGY_OPERATION,
        observations=observations,
        site_model_id=model.id,
    ) == len(observations)
    assert (
        project_spatial_observations(
            db_session,
            project_id=project.id,
            source_asset_id=uuid.uuid4(),
            source_asset_kind=AssetKind.ONTOLOGY_OPERATION,
            observations=[
                SpatialObservation(
                    entity_id=item.id,
                    frame_entity_id=room.id,
                    x_m=-8,
                    y_m=0,
                    z_m=0.5,
                    observed_at=observed_at - timedelta(hours=1),
                    confidence=1.0,
                    source_locator={"observer_entity_id": str(uuid.uuid4())},
                )
            ],
            site_model_id=model.id,
        )
        == 1
    )

    after = capture_spatial_world_snapshot(db_session, model=model)
    frame = _frame(after.snapshot, item.id)
    belief = frame["belief"]
    raw_claims = list(
        db_session.exec(
            select(SpatialFrameTransform).where(
                col(SpatialFrameTransform.child_entity_id) == item.id
            )
        ).all()
    )

    assert after.schema_version == 9
    assert frame["source_locator"]["kind"] == "spatial_belief"
    assert frame["source_locator"]["evidence_count"] == 4
    assert frame["source_locator"]["included_evidence_count"] == 3
    assert frame["position_m"] == pytest.approx((1.0, 0.0, 0.5), abs=0.025)
    assert belief["schema"] == "lodge.spatial-belief.v1"
    assert belief["method"] == "robust_weighted_consensus"
    assert belief["status"] == "conflicted"
    assert belief["evidence_count"] == 4
    assert belief["included_evidence_count"] == 3
    assert sum(row["included"] for row in belief["evidence"]) == 3
    assert {row["source_locator"]["observer_entity_id"] for row in belief["evidence"]} == {
        str(observer_id) for observer_id in observer_ids
    }
    assert len(raw_claims) == 6
    assert _frame(before.snapshot, item.id)["position_m"] == [0.0, 0.0, 0.5]
    response = admin_client.get(f"/api/network/site-models/{model.id}/placements")
    assert response.status_code == 200, response.text
    live = next(row for row in response.json()["placements"] if row["entity_id"] == str(item.id))
    assert live["belief"] == {
        key: belief[key]
        for key in (
            "method",
            "status",
            "evidence_count",
            "included_evidence_count",
            "tolerance_m",
            "orientation_tolerance_degrees",
            "max_residual_m",
            "max_orientation_residual_degrees",
        )
    }
    assert "evidence" not in live["belief"]


def test_snapshot_does_not_invent_a_midpoint_for_two_conflicting_claims(
    db_session: Session,
    project: Project,
) -> None:
    room, model = _ready_room_model(db_session, project)
    item = _placed_item(db_session, project=project, model=model, name="Conflicted workpiece")
    observed_at = datetime(2026, 8, 24, 1, 0, tzinfo=timezone.utc)
    claims = [
        SpatialObservation(
            entity_id=item.id,
            frame_entity_id=room.id,
            x_m=x_m,
            y_m=0,
            z_m=0.5,
            observed_at=observed_at,
            confidence=confidence,
            source_locator={"observer_entity_id": str(uuid.uuid4())},
        )
        for x_m, confidence in ((1.0, 0.8), (3.0, 0.95))
    ]
    project_spatial_observations(
        db_session,
        project_id=project.id,
        source_asset_id=uuid.uuid4(),
        source_asset_kind=AssetKind.ONTOLOGY_OPERATION,
        observations=claims,
        site_model_id=model.id,
    )

    frame = _frame(capture_spatial_world_snapshot(db_session, model=model).snapshot, item.id)

    assert frame["position_m"] == [3.0, 0.0, 0.5]
    assert frame["belief"]["method"] == "conflict_select_highest_confidence"
    assert frame["belief"]["status"] == "conflicted"


def test_snapshot_rejects_an_invalid_site_model_belief_policy(
    db_session: Session,
    project: Project,
    admin_client: TestClient,
) -> None:
    _room, model = _ready_room_model(db_session, project)
    model.manifest = {
        **dict(model.manifest or {}),
        "spatial_belief_policy": {"fusion_window_ms": 0},
    }
    db_session.add(model)
    db_session.flush()

    with pytest.raises(ValueError, match="fusion_window_ms is outside supported bounds"):
        capture_spatial_world_snapshot(db_session, model=model)
    response = admin_client.get(f"/api/network/site-models/{model.id}/placements")
    assert response.status_code == 409
    assert response.json()["detail"] == (
        "site-model spatial belief fusion_window_ms is outside supported bounds"
    )


def test_snapshot_rejects_a_fictional_average_orientation(
    db_session: Session,
    project: Project,
) -> None:
    room, model = _ready_room_model(db_session, project)
    item = _placed_item(db_session, project=project, model=model, name="Rotated workpiece")
    observed_at = datetime(2026, 8, 24, 1, 0, tzinfo=timezone.utc)
    observations = [
        SpatialObservation(
            entity_id=item.id,
            frame_entity_id=room.id,
            x_m=1,
            y_m=0,
            z_m=0.5,
            observed_at=observed_at,
            confidence=confidence,
            orientation_quaternion=orientation,
            source_locator={"observer_entity_id": str(uuid.uuid4())},
        )
        for confidence, orientation in (
            (0.8, (0.0, 0.0, 0.0, 1.0)),
            (0.95, (0.0, 0.0, 1.0, 0.0)),
        )
    ]
    project_spatial_observations(
        db_session,
        project_id=project.id,
        source_asset_id=uuid.uuid4(),
        source_asset_kind=AssetKind.ONTOLOGY_OPERATION,
        observations=observations,
        site_model_id=model.id,
    )

    frame = _frame(capture_spatial_world_snapshot(db_session, model=model).snapshot, item.id)

    assert frame["orientation_quaternion"] == [0.0, 0.0, 1.0, 0.0]
    assert frame["belief"]["method"] == "conflict_select_highest_confidence"
    assert frame["belief"]["max_orientation_residual_degrees"] == pytest.approx(180.0)


def _frame(snapshot: dict, entity_id: uuid.UUID) -> dict:
    entity = next(row for row in snapshot["entities"] if row["id"] == str(entity_id))
    return entity["frame"]


def _placed_item(
    db_session: Session,
    *,
    project: Project,
    model: SiteModelVersion,
    name: str,
) -> Entity:
    setup_run, setup_envelope = start_projection_run(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.ENTITY,
        source_asset_id=uuid.uuid4(),
        trigger_kind="test",
        projector_id="spatial_belief_fixture",
        write_scope=f"test:spatial_belief_fixture:{uuid.uuid4()}",
    )
    item = create_entity(
        db_session,
        project.id,
        "object",
        name,
        projection_envelope=setup_envelope,
    )
    place_entity(
        db_session,
        model=model,
        entity=item,
        x_m=0,
        y_m=0,
        z_m=0.5,
        observed_at=None,
        dimensions_m=(0.1, 0.1, 0.1),
        projection_envelope=setup_envelope,
    )
    complete_projection_run(db_session, setup_run)
    return item
