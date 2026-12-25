from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.api.network.spatial_snapshot_placements import _geometry_render_mode
from backend.core.files.persistence import create_file_asset
from backend.core.middleware.principal_context import AccessPrincipal
from backend.core.ontology.registry.core import create_entity
from backend.models.access.users import User
from backend.models.knowledge.site_models import SpatialWorldSnapshot
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.ontology.projection.contract import (
    complete_projection_run,
    start_projection_run,
)
from backend.modules.ontology.spatial.geometry import bind_glb_geometry
from backend.modules.ontology.spatial.placements import place_entity, set_frame_transform
from backend.modules.ontology.spatial.snapshots import capture_spatial_world_snapshot
from backend.modules.permissions import add_member
from backend.scripts.seeds.seed_site_model_demo import _glb
from backend.tests.support.alert_seed_helpers import operational_facility_type
from backend.tests.integration.network.test_spatial_placements import _ready_room_model
from backend.tests.support.guest_access import define_dimension, grant_principal, restrict_entity


def test_snapshot_geometry_render_mode_defaults_and_validates() -> None:
    assert _geometry_render_mode({"kind": "box"}) == "overlay_and_reconstruction"
    assert (
        _geometry_render_mode({"kind": "box", "render_mode": "reconstruction_only"})
        == "reconstruction_only"
    )
    with pytest.raises(ValueError, match="render mode is invalid"):
        _geometry_render_mode({"kind": "box", "render_mode": "unexpected"})


def _snapshot_scene(
    session: Session,
    project: Project,
    *,
    restrict_sensor: bool = False,
) -> tuple[SpatialWorldSnapshot, uuid.UUID, uuid.UUID]:
    operational_facility_type(session, project)
    room, model = _ready_room_model(session, project)
    source_id = uuid.uuid4()
    run, envelope = start_projection_run(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.ENTITY,
        source_asset_id=source_id,
        trigger_kind="test",
        projector_id="snapshot_endpoint_fixture",
        write_scope=f"snapshot-endpoint:{source_id}",
    )
    sensor = create_entity(
        session,
        project.id,
        "facility",
        "Restricted camera" if restrict_sensor else "Kitchen camera",
        projection_envelope=envelope,
    )
    cup = create_entity(
        session,
        project.id,
        "facility",
        "Measured cup",
        projection_envelope=envelope,
    )
    place_entity(
        session,
        model=model,
        entity=sensor,
        x_m=1.0,
        y_m=0.0,
        z_m=1.5,
        observed_at=None,
        dimensions_m=(0.1, 0.1, 0.1),
        projection_envelope=envelope,
    )
    geometry_file = create_file_asset(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        created_by=project.owner_id,
        data=_glb(boxes=[(0, 0, 0, 0.08, 0.08, 0.12)]),
        filename="measured-cup.glb",
        content_type="model/gltf-binary",
    )
    cup_geometry = bind_glb_geometry(
        session,
        model=model,
        entity=cup,
        source_file=geometry_file,
        projection_envelope=envelope,
    )
    set_frame_transform(
        session,
        model=model,
        child=cup,
        parent=sensor,
        position_m=(0.4, -0.2, -0.7),
        observed_at=None,
        projection_envelope=envelope,
    )
    complete_projection_run(session, run)
    snapshot = capture_spatial_world_snapshot(
        session,
        model=model,
        captured_by=project.owner_id,
        label="Kitchen before retrieval",
    )
    session.commit()
    return snapshot, sensor.id, cup_geometry.id


def test_snapshot_placements_preserve_frozen_box_and_glb_geometry(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    snapshot, sensor_id, cup_geometry_id = _snapshot_scene(db_session, project)

    response = admin_client.get(f"/api/network/spatial-world-snapshots/{snapshot.id}/placements")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["snapshot"] == {
        "id": str(snapshot.id),
        "site_model_id": str(snapshot.site_model_id),
        "source_operation_run_id": None,
        "label": "Kitchen before retrieval",
        "captured_at": snapshot.captured_at.isoformat().replace("+00:00", "Z"),
        "content_hash": snapshot.content_hash,
    }
    placements = {row["entity_id"]: row for row in body["placements"]}
    assert placements[str(sensor_id)]["geometry"] == {
        "kind": "box",
        "dimensions_m": [0.1, 0.1, 0.1],
    }
    assert placements[str(sensor_id)]["render_mode"] == "overlay_and_reconstruction"
    assert placements[str(sensor_id)]["assurance"] == {
        "status": "accepted_unlocated",
        "geometry_fidelity": "parametric_envelope",
        "geometry_review_status": "accepted",
        "placement_review_status": "accepted",
        "placement_evidence": "projection_only",
    }
    cup = next(row for row in body["placements"] if row["canonical_name"] == "Measured cup")
    assert cup["position"] == [1.4, -0.2, 0.8]
    assert cup["geometry"]["kind"] == "glb"
    assert cup["geometry"]["url"] == (
        f"/network/site-models/{project.id}/{snapshot.site_model_id}/"
        f"entity-geometries/{cup_geometry_id}/content"
    )
    assert cup["geometry"]["local_bounds_m"]["basis"] == "source_visual_aabb"
    assert cup["geometry"]["local_bounds_m"]["center"] == pytest.approx([0.0, -0.06, 0.0])
    assert cup["geometry"]["local_bounds_m"]["dimensions"] == pytest.approx([0.08, 0.12, 0.08])
    assert cup["render_mode"] == "overlay_and_reconstruction"
    assert cup["assurance"]["geometry_fidelity"] == "source_geometry"
    assert cup["assurance"]["status"] == "accepted_unlocated"


def test_snapshot_placements_fail_closed_when_payload_is_tampered(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    snapshot, _sensor_id, _geometry_id = _snapshot_scene(db_session, project)
    snapshot.snapshot = {**snapshot.snapshot, "label": "tampered"}
    db_session.add(snapshot)
    db_session.commit()

    response = admin_client.get(f"/api/network/spatial-world-snapshots/{snapshot.id}/placements")

    assert response.status_code == 409
    assert response.json()["detail"] == "world snapshot failed integrity verification"


def test_snapshot_placements_cannot_cross_the_selected_branch(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    snapshot, _sensor_id, _geometry_id = _snapshot_scene(db_session, project)
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"other-world-{uuid.uuid4().hex[:8]}",
    )
    db_session.add(branch)
    db_session.commit()

    response = admin_client.get(
        f"/api/network/spatial-world-snapshots/{snapshot.id}/placements",
        headers={"X-Lodge-Branch-Id": str(branch.id)},
    )

    assert response.status_code == 404
    assert response.json()["detail"] == "World snapshot not found"


def test_snapshot_placements_hide_geometry_behind_a_denied_frame(
    user_client: TestClient,
    db_session: Session,
    normal_user: User,
    project: Project,
) -> None:
    snapshot, sensor_id, _geometry_id = _snapshot_scene(db_session, project, restrict_sensor=True)
    defined = define_dimension(db_session, project, "clearance", ["sensors"])
    restrict_entity(db_session, defined, sensor_id, "sensors")
    add_member(
        db_session,
        project_id=project.id,
        user_id=normal_user.id,
        role="viewer",
        added_by=project.owner_id,
    )
    db_session.commit()

    url = f"/api/network/spatial-world-snapshots/{snapshot.id}/placements"
    response = user_client.get(url)

    assert response.status_code == 200, response.text
    # The cup is framed by the hidden sensor, so it is withheld with it.
    assert response.json()["placements"] == []
    assert "Restricted camera" not in response.text

    grant_principal(db_session, defined, AccessPrincipal("user", str(normal_user.id)), "sensors")
    db_session.commit()
    entitled = user_client.get(url)
    assert entitled.status_code == 200, entitled.text
    assert {row["canonical_name"] for row in entitled.json()["placements"]} == {
        "Restricted camera",
        "Measured cup",
    }
