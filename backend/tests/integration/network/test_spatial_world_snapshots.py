from __future__ import annotations

import uuid
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlmodel import Session, select

from backend.core.files import persistence as file_persistence
from backend.core.files.persistence import create_file_asset
from backend.core.ontology.registry.core import create_entity
from backend.core.ontology.registry.relationships import create_relationship
from backend.models.file_asset import FileAsset
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.site_models import SpatialWorldSnapshot
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.ontology.operations.object_state import (
    ensure_object_state,
    record_state_transition,
)
from backend.modules.ontology.projection.contract import (
    complete_projection_run,
    start_projection_run,
)
from backend.modules.ontology.spatial import geometry as spatial_geometry
from backend.modules.ontology.spatial.geometry import bind_glb_geometry
from backend.modules.ontology.spatial.placements import place_entity, set_frame_transform
from backend.modules.ontology.spatial.snapshots import (
    capture_spatial_world_snapshot,
    verify_spatial_world_snapshot,
)
from backend.scripts.seeds.seed_site_model_demo import _glb
from backend.tests.support.alert_seed_helpers import operational_facility_type
from backend.tests.integration.network.test_spatial_placements import _ready_room_model


def test_snapshot_freezes_entities_states_geometry_frames_and_relationships(
    db_session: Session,
    project: Project,
) -> None:
    operational_facility_type(db_session, project)
    room, model = _ready_room_model(db_session, project)
    source_id = uuid.uuid4()
    run, envelope = start_projection_run(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.ENTITY,
        source_asset_id=source_id,
        trigger_kind="test",
        projector_id="snapshot_fixture",
        write_scope=f"snapshot:{source_id}",
    )
    sensor = create_entity(
        db_session,
        project.id,
        "facility",
        "Kitchen camera",
        properties={"serial": "cam-1"},
        projection_envelope=envelope,
    )
    cup = create_entity(
        db_session,
        project.id,
        "facility",
        "Blue cup",
        properties={"material": "ceramic"},
        projection_envelope=envelope,
    )
    place_entity(
        db_session,
        model=model,
        entity=sensor,
        x_m=2,
        y_m=0,
        z_m=1.5,
        observed_at=None,
        dimensions_m=(0.1, 0.1, 0.1),
        projection_envelope=envelope,
    )
    place_entity(
        db_session,
        model=model,
        entity=cup,
        parent_frame=sensor,
        x_m=1,
        y_m=0.5,
        z_m=-0.5,
        observed_at=None,
        dimensions_m=(0.08, 0.08, 0.12),
        projection_envelope=envelope,
    )
    create_relationship(
        db_session,
        project.id,
        cup.id,
        sensor.id,
        "observed_by",
        {"source": "camera"},
        projection_envelope=envelope,
    )
    cup_state = ensure_object_state(db_session, cup)
    record_state_transition(
        db_session,
        object_state=cup_state,
        entity=cup,
        to_state="stuck",
        actor_kind="system",
    )
    complete_projection_run(db_session, run)

    snapshot = capture_spatial_world_snapshot(
        db_session,
        model=model,
        captured_by=project.owner_id,
        label="Kitchen before retrieval",
    )
    db_session.commit()

    stored = db_session.exec(select(SpatialWorldSnapshot)).one()
    assert stored.id == snapshot.id
    assert stored.schema_version == 9
    assert stored.snapshot["schema_version"] == 9
    assert stored.snapshot["site_model"]["observed_at"] == model.observed_at.isoformat()
    assert stored.entity_count == 3
    assert stored.relationship_count == 1
    assert verify_spatial_world_snapshot(stored)
    assert stored.snapshot["tenant_id"] == str(project.tenant_id)
    entities = {row["id"]: row for row in stored.snapshot["entities"]}
    cup_payload = entities[str(cup.id)]
    assert cup_payload["properties"] == {"material": "ceramic"}
    assert cup_payload["state"]["state"] == "stuck"
    assert cup_payload["geometry"]["dimensions_m"] == [0.08, 0.08, 0.12]
    assert cup_payload["frame"]["position_m"] == pytest.approx([3.0, 0.5, 1.0])
    assert cup_payload["frame"]["frame_path_entity_ids"] == [
        str(cup.id),
        str(sensor.id),
        str(room.id),
    ]
    assert cup_payload["frame"]["source_locator"] is None
    assert cup_payload["frame"]["claim_fingerprint"] is None
    assert stored.snapshot["relationships"][0]["relationship_type"] == "observed_by"

    cup.properties = {"material": "glass"}
    db_session.add(cup)
    db_session.commit()
    db_session.refresh(stored)
    assert stored.snapshot["entities"][
        next(
            index
            for index, row in enumerate(stored.snapshot["entities"])
            if row["id"] == str(cup.id)
        )
    ]["properties"] == {"material": "ceramic"}
    assert verify_spatial_world_snapshot(stored)


def test_snapshot_freezes_cad_node_part_identity_with_source_metric_pose(
    db_session: Session,
    project: Project,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    operational_facility_type(db_session, project)
    _room, model = _ready_room_model(db_session, project)
    storage = LocalFilesystemBackend(
        tmp_path / "snapshot-cad", signing_secret="test-signing-secret-32-chars"
    )
    monkeypatch.setattr(file_persistence, "get_object_storage", lambda: storage)
    monkeypatch.setattr(spatial_geometry, "get_object_storage", lambda: storage)
    payload = _glb(boxes=[(0, 0, 0, 1.0, 0.6, 0.4)])
    geometry_file = create_file_asset(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        created_by=project.owner_id,
        data=payload,
        filename="camera-assembly.glb",
        content_type="model/gltf-binary",
    )
    run, envelope = start_projection_run(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.FILE,
        source_asset_id=geometry_file.id,
        trigger_kind="test",
        projector_id="snapshot_cad_binding_fixture",
        write_scope=f"snapshot-cad:{geometry_file.id}",
    )
    assembly = create_entity(
        db_session,
        project.id,
        "assembly",
        "Camera assembly",
        projection_envelope=envelope,
    )
    camera = create_entity(
        db_session,
        project.id,
        "part",
        "Camera module",
        projection_envelope=envelope,
    )
    root = db_session.get(Entity, model.facility_entity_id)
    assert root is not None
    set_frame_transform(
        db_session,
        model=model,
        child=assembly,
        parent=root,
        position_m=(1.0, 2.0, 0.5),
        observed_at=model.observed_at,
        projection_envelope=envelope,
    )
    binding = bind_glb_geometry(
        db_session,
        model=model,
        entity=assembly,
        source_file=geometry_file,
        projection_envelope=envelope,
        visual_node_bindings=[
            {"entity_id": camera.id, "node_path": ["node_0"]}
        ],
    )
    create_relationship(
        db_session,
        project.id,
        camera.id,
        assembly.id,
        "part_of",
        {"source": "vendor_cad_node"},
        projection_envelope=envelope,
    )
    complete_projection_run(db_session, run)

    snapshot = capture_spatial_world_snapshot(db_session, model=model)
    entities = {row["id"]: row for row in snapshot.snapshot["entities"]}

    assert entities[str(assembly.id)]["geometry"]["visual_node_bindings"] == [
        {"entity_id": str(camera.id), "node_path": ["node_0"]}
    ]
    assert entities[str(assembly.id)]["geometry"]["visual_node_frames"] == [
        {
            "entity_id": str(camera.id),
            "node_path": ["node_0"],
            "local_position_m": [0.0, 0.0, 0.0],
            "local_orientation_quaternion": pytest.approx(
                [2**-0.5, 0.0, 0.0, 2**-0.5]
            ),
        }
    ]
    assert entities[str(camera.id)]["geometry"] is None
    assert entities[str(camera.id)]["frame"] == {
        "root": False,
        "embedded_visual": {
            "source_entity_id": str(assembly.id),
            "binding_id": str(binding.id),
            "node_path": ["node_0"],
        },
        "frame_path_entity_ids": [
            str(camera.id),
            str(assembly.id),
            str(model.facility_entity_id),
        ],
        "metric_pose_available": True,
        "local_position_m": [0.0, 0.0, 0.0],
        "local_orientation_quaternion": pytest.approx(
            [2**-0.5, 0.0, 0.0, 2**-0.5]
        ),
        "position_m": [1.0, 2.0, 0.5],
        "orientation_quaternion": pytest.approx(
            [2**-0.5, 0.0, 0.0, 2**-0.5]
        ),
        "constraints": [],
    }
    assert any(
        row["relationship_type"] == "part_of"
        and row["from_entity_id"] == str(camera.id)
        for row in snapshot.snapshot["relationships"]
    )
    assert verify_spatial_world_snapshot(snapshot)

    # Migration 0581 intentionally leaves historical bindings unbackfilled:
    # a missing source-derived frame must remain explicit, never invented.
    binding.visual_node_frames = []
    db_session.add(binding)
    db_session.flush()
    legacy_snapshot = capture_spatial_world_snapshot(db_session, model=model)
    legacy_entities = {row["id"]: row for row in legacy_snapshot.snapshot["entities"]}
    assert legacy_entities[str(camera.id)]["frame"]["metric_pose_available"] is False
    assert (
        legacy_entities[str(camera.id)]["frame"]["metric_pose_unavailable_reason"]
        == "source_node_frame_not_materialized"
    )


def test_snapshot_refuses_disconnected_geometry(
    db_session: Session,
    project: Project,
) -> None:
    _room, model = _ready_room_model(db_session, project)
    source_id = uuid.uuid4()
    run, envelope = start_projection_run(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.ENTITY,
        source_asset_id=source_id,
        trigger_kind="test",
        projector_id="snapshot_fixture",
        write_scope=f"snapshot:{source_id}",
    )
    entity = create_entity(
        db_session,
        project.id,
        "object",
        "Unplaced object",
        projection_envelope=envelope,
    )
    from backend.modules.ontology.spatial.geometry import ensure_box_geometry

    ensure_box_geometry(
        db_session,
        model=model,
        entity=entity,
        dimensions_m=(1, 1, 1),
        projection_envelope=envelope,
    )
    complete_projection_run(db_session, run)

    with pytest.raises(ValueError, match="disconnected"):
        capture_spatial_world_snapshot(db_session, model=model)


def test_snapshot_refuses_unknown_capture_actor(
    db_session: Session,
    project: Project,
) -> None:
    _room, model = _ready_room_model(db_session, project)

    with pytest.raises(ValueError, match="capture actor"):
        capture_spatial_world_snapshot(
            db_session,
            model=model,
            captured_by=uuid.uuid4(),
        )


def test_snapshot_refuses_unhashed_site_model_source(
    db_session: Session,
    project: Project,
) -> None:
    _room, model = _ready_room_model(db_session, project)
    source = db_session.get(FileAsset, model.source_file_id)
    assert source is not None
    source.content_hash = None
    db_session.add(source)
    db_session.flush()

    with pytest.raises(ValueError, match="unavailable or unhashed"):
        capture_spatial_world_snapshot(db_session, model=model)


def test_snapshot_hash_detects_payload_tampering(
    db_session: Session,
    project: Project,
) -> None:
    _room, model = _ready_room_model(db_session, project)
    snapshot = capture_spatial_world_snapshot(db_session, model=model)
    assert verify_spatial_world_snapshot(snapshot)

    snapshot.snapshot = {**snapshot.snapshot, "schema_version": 999}
    assert not verify_spatial_world_snapshot(snapshot)


def test_snapshot_verifier_detects_row_metadata_tampering(
    db_session: Session,
    project: Project,
) -> None:
    _room, model = _ready_room_model(db_session, project)
    snapshot = capture_spatial_world_snapshot(
        db_session,
        model=model,
        label="Before simulation",
    )
    assert verify_spatial_world_snapshot(snapshot)

    snapshot.entity_count += 1
    assert not verify_spatial_world_snapshot(snapshot)
    snapshot.entity_count -= 1
    snapshot.label = "Changed after capture"
    assert not verify_spatial_world_snapshot(snapshot)


def test_snapshot_verifies_after_round_trip_in_a_non_utc_database_session(
    db_session: Session,
    project: Project,
) -> None:
    _room, model = _ready_room_model(db_session, project)
    snapshot = capture_spatial_world_snapshot(db_session, model=model)
    snapshot_id = snapshot.id
    db_session.commit()

    db_session.execute(text("SET LOCAL TIME ZONE 'America/Chicago'"))
    db_session.expire_all()
    stored = db_session.get(SpatialWorldSnapshot, snapshot_id)

    assert stored is not None
    assert stored.captured_at.utcoffset() is not None
    assert verify_spatial_world_snapshot(stored)
