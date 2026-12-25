from __future__ import annotations

import math
import uuid
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.modules.ontology.spatial.placements import (
    SpatialObservation,
    project_spatial_observations,
)
from backend.modules.ontology.spatial.snapshots import capture_spatial_world_snapshot
from backend.tests.integration.network.test_spatial_belief_fusion import (
    _frame,
    _placed_item,
    _ready_room_model,
)

pytestmark = pytest.mark.integration


def test_quantified_uncertainty_survives_projection_live_read_and_snapshot(
    db_session: Session,
    project: Project,
    admin_client: TestClient,
) -> None:
    room, model = _ready_room_model(db_session, project)
    item = _placed_item(db_session, project=project, model=model, name="Measured payload")
    uncertainty = {
        "schema": "lodge.spatial-transform-uncertainty.v1",
        "distribution": "bounded_se3",
        "perturbation": "left_se3",
        "half_widths": [0.01, 0.02, 0.03, math.radians(1), math.radians(2), math.radians(3)],
    }

    assert project_spatial_observations(
        db_session,
        project_id=project.id,
        source_asset_id=uuid.uuid4(),
        observations=[
            SpatialObservation(
                entity_id=item.id,
                frame_entity_id=room.id,
                x_m=0.4,
                y_m=-0.2,
                z_m=0.6,
                observed_at=datetime.now(timezone.utc),
                confidence=0.95,
                uncertainty=uncertainty,
            )
        ],
        site_model_id=model.id,
    ) == 1

    response = admin_client.get(f"/api/network/site-models/{model.id}/placements")
    assert response.status_code == 200
    placement = next(
        row for row in response.json()["placements"] if row["entity_id"] == str(item.id)
    )
    assert placement["uncertainty"]["status"] == "quantified"
    assert placement["uncertainty"]["distribution"] == "bounded_se3"
    assert placement["uncertainty"]["translation_half_width_m"] == [0.01, 0.02, 0.03]
    assert placement["uncertainty"]["rotation_half_width_degrees"] == pytest.approx([1, 2, 3])

    snapshot = capture_spatial_world_snapshot(db_session, model=model)
    frame = _frame(snapshot.snapshot, item.id)
    assert snapshot.schema_version == 9
    assert frame["uncertainty"]["status"] == "quantified"
    assert frame["uncertainty"]["contributing_transform_ids"] == [placement["id"]]


def test_unquantified_transform_is_explicitly_unknown(
    db_session: Session,
    project: Project,
    admin_client: TestClient,
) -> None:
    _room, model = _ready_room_model(db_session, project)
    item = _placed_item(db_session, project=project, model=model, name="Nominal payload")

    response = admin_client.get(f"/api/network/site-models/{model.id}/placements")
    assert response.status_code == 200
    placement = next(
        row for row in response.json()["placements"] if row["entity_id"] == str(item.id)
    )
    assert placement["uncertainty"] == {
        "status": "unknown",
        "reason": "missing_source_uncertainty",
        "missing_transform_ids": [placement["id"]],
    }
