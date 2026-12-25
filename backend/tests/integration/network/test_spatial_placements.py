from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

import pytest
from sqlmodel import Session, col, select

from backend.core.files.persistence import create_file_asset
from backend.core.ontology.branch_scope import project_branch_scope
from backend.core.ontology.registry.core import create_entity
from backend.core.spatial.reconstruction import create_reconstruction_revision
from backend.models.file_asset import FileAsset
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.site_models import (
    SiteModelEntityGeometry,
    SiteModelVersion,
    SpatialFrameTransform,
)
from backend.models.knowledge.spatial_transform_reviews import SpatialFrameTransformReview
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.models.tenants.tenants import Tenant
from backend.modules.assets import AssetKind
from backend.modules.object_storage import get_object_storage
from backend.modules.ontology.hive.observations import HiveObservation, ingest_hive_observations
from backend.modules.ontology.hive.sensors import SensorHeartbeat, ingest_sensor_heartbeats
from backend.modules.ontology.projection.contract import (
    complete_projection_run,
    start_projection_run,
)
from backend.modules.ontology.spatial.frame_graph import (
    latest_frame_transforms,
    resolve_frame_poses,
)
from backend.modules.ontology.spatial.geometry import bind_glb_geometry
from backend.modules.ontology.spatial.placements import (
    SpatialObservation,
    place_entity,
    project_spatial_observations,
    set_frame_transform,
)
from backend.modules.ontology.spatial.transform_reviews import append_transform_review
from backend.scripts.seeds.seed_site_model_demo import _glb


def _ready_room_model(db_session: Session, project: Project) -> tuple[Entity, SiteModelVersion]:
    if db_session.get(Tenant, project.tenant_id) is None:
        db_session.add(
            Tenant(
                id=project.tenant_id,
                name=f"Spatial test tenant {project.id}",
                slug=f"spatial-{project.id.hex[:12]}",
                status="active",
            )
        )
        db_session.flush()
    source_id = uuid.uuid4()
    run, envelope = start_projection_run(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.ENTITY,
        source_asset_id=source_id,
        trigger_kind="test",
        projector_id="test_entities",
        write_scope=f"test:{source_id}",
    )
    room = create_entity(
        db_session,
        project.id,
        "room",
        "Test room",
        projection_envelope=envelope,
    )
    complete_projection_run(db_session, run)
    source = FileAsset(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="room",
        filename="room.glb",
        content_type="model/gltf-binary",
        size_bytes=1,
        blob_key="tests/room.glb",
        content_hash="0" * 64,
    )
    db_session.add(source)
    db_session.flush()
    model = SiteModelVersion(
        tenant_id=project.tenant_id,
        project_id=project.id,
        facility_entity_id=room.id,
        source_file_id=source.id,
        name="Test room model",
        version=1,
        source_format="glb",
        status="ready",
        manifest={"root": "tileset.json", "paths": ["tileset.json", "model.glb"]},
        activated_at=datetime.now(timezone.utc),
    )
    db_session.add(model)
    db_session.flush()
    return room, model


def test_reconstruction_revision_reuses_validated_assets_without_source_blob(
    db_session: Session,
    project: Project,
) -> None:
    _room, source_model = _ready_room_model(db_session, project)
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"reconstruction-{uuid.uuid4().hex[:8]}",
        clock_at=datetime.now(timezone.utc),
    )
    db_session.add(branch)
    db_session.commit()
    db_session.refresh(source_model)
    source_model_id = source_model.id
    branch_id = branch.id

    with project_branch_scope(branch_id):
        source_id = uuid.uuid4()
        run, envelope = start_projection_run(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            source_asset_kind=AssetKind.ENTITY,
            source_asset_id=source_id,
            trigger_kind="test",
            projector_id="test_reconstruction",
            write_scope=f"test:{source_id}",
        )
        reconstructed = create_entity(
            db_session,
            project.id,
            "counter",
            "Reconstructed counter",
            projection_envelope=envelope,
        )
        complete_projection_run(db_session, run)

        revision = create_reconstruction_revision(
            db_session,
            project_id=project.id,
            source=source_model,
            revision_name="Reconstruction v1",
            specs=[
                {
                    "entity_id": str(reconstructed.id),
                    "name": reconstructed.canonical_name,
                    "position_m": [1.0, 2.0, 0.5],
                    "dimensions_m": [2.0, 0.6, 1.0],
                    "confidence": 0.8,
                    "evidence": "Observed in the validated source scan.",
                }
            ],
            actor_id=None,
            trigger_kind="test",
            projector_id="test_reconstruction",
        )

        assert revision.status == "ready"
        assert revision.project_branch_id == branch_id
        assert revision.manifest["asset_source_model_id"] == str(source_model_id)
        assert revision.manifest["paths"] == ["tileset.json", "model.glb"]
        assert revision.progress == {"stage": "ready", "completed": 2, "total": 2}


def test_calibrated_observation_projects_without_mutating_entity_properties(
    db_session: Session,
    project: Project,
) -> None:
    room, model = _ready_room_model(db_session, project)
    source_id = uuid.uuid4()
    run, envelope = start_projection_run(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.ENTITY,
        source_asset_id=source_id,
        trigger_kind="test",
        projector_id="test_entities",
        write_scope=f"test:{source_id}",
    )
    observed = create_entity(
        db_session,
        project.id,
        "hive_object",
        "Observed mug",
        properties={"object_class": "mug"},
        projection_envelope=envelope,
    )
    complete_projection_run(db_session, run)
    observed_at = datetime(2026, 8, 20, 17, 0, tzinfo=timezone.utc)

    count = project_spatial_observations(
        db_session,
        project_id=project.id,
        source_asset_id=uuid.uuid4(),
        observations=[
            SpatialObservation(
                entity_id=observed.id,
                frame_entity_id=room.id,
                x_m=1.2,
                y_m=-0.4,
                z_m=0.8,
                observed_at=observed_at,
                confidence=0.93,
            )
        ],
        projector_id="test_sensor_feed",
    )

    transform = db_session.exec(select(SpatialFrameTransform)).one()
    geometry = db_session.exec(select(SiteModelEntityGeometry)).one()
    assert count == 1
    assert transform.parent_entity_id == room.id
    assert (transform.x_m, transform.y_m, transform.z_m) == (1.2, -0.4, 0.8)
    assert transform.observed_at == observed_at
    assert transform.projector_id == "test_sensor_feed"
    assert transform.confidence == 0.93
    assert geometry.geometry_kind == "box"
    assert (geometry.width_m, geometry.depth_m, geometry.height_m) == (0.25, 0.25, 0.25)
    assert observed.properties == {"object_class": "mug"}


def test_transform_reviews_are_append_only_and_drive_effective_selection(
    db_session: Session,
    project: Project,
) -> None:
    room, model = _ready_room_model(db_session, project)
    source_id = uuid.uuid4()
    run, envelope = start_projection_run(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.ENTITY,
        source_asset_id=source_id,
        trigger_kind="test",
        projector_id="test_reviewed_placement",
        write_scope=f"test:{source_id}",
    )
    camera = create_entity(
        db_session,
        project.id,
        "camera",
        "Uncalibrated camera",
        projection_envelope=envelope,
    )
    transform = set_frame_transform(
        db_session,
        model=model,
        child=camera,
        parent=room,
        position_m=(0.2, 0.0, 0.7),
        observed_at=None,
        projection_envelope=envelope,
    )
    complete_projection_run(db_session, run)
    original_status = transform.review_status
    request_id = uuid.uuid4()
    evidence = [
        {
            "kind": "measurement",
            "summary": "No surveyed vehicle datum or mount calibration was supplied.",
            "locator": {"fields": ["position_m", "orientation_quaternion"]},
        }
    ]

    first, created = append_transform_review(
        db_session,
        model=model,
        transform=transform,
        request_id=request_id,
        decision="request_revision",
        rationale="Placement cannot be accepted without a measured mount transform.",
        evidence=evidence,
        reviewer_id=None,
    )
    retry, retry_created = append_transform_review(
        db_session,
        model=model,
        transform=transform,
        request_id=request_id,
        decision="request_revision",
        rationale="Placement cannot be accepted without a measured mount transform.",
        evidence=evidence,
        reviewer_id=None,
    )

    selected = latest_frame_transforms(
        db_session,
        model=model,
        as_of=datetime.now(timezone.utc),
    )
    db_session.refresh(transform)
    assert created is True
    assert retry_created is False
    assert retry.id == first.id
    assert len(db_session.exec(select(SpatialFrameTransformReview)).all()) == 1
    assert transform.review_status == original_status == "accepted"
    assert selected[0].review_status == "proposed"


def test_rejected_transform_review_removes_claim_from_active_frame_graph(
    db_session: Session,
    project: Project,
) -> None:
    room, model = _ready_room_model(db_session, project)
    source_id = uuid.uuid4()
    run, envelope = start_projection_run(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.ENTITY,
        source_asset_id=source_id,
        trigger_kind="test",
        projector_id="test_rejected_placement",
        write_scope=f"test:{source_id}",
    )
    camera = create_entity(
        db_session,
        project.id,
        "camera",
        "Rejected camera",
        projection_envelope=envelope,
    )
    transform = set_frame_transform(
        db_session,
        model=model,
        child=camera,
        parent=room,
        position_m=(0.2, 0.0, 0.7),
        observed_at=None,
        projection_envelope=envelope,
    )
    complete_projection_run(db_session, run)
    append_transform_review(
        db_session,
        model=model,
        transform=transform,
        request_id=uuid.uuid4(),
        decision="reject",
        rationale="The proposed mount intersects the vehicle body envelope.",
        evidence=[
            {
                "kind": "measurement",
                "summary": "Clearance analysis reports a body-envelope collision.",
                "locator": {"constraint": "mount_clearance", "result": "failed"},
            }
        ],
        reviewer_id=None,
    )

    assert (
        latest_frame_transforms(
            db_session,
            model=model,
            as_of=datetime.now(timezone.utc),
        )
        == []
    )


@pytest.mark.usefixtures("acting_admin")
def test_hive_feeds_write_placements_not_spatial_entity_properties(
    db_session: Session,
    project: Project,
) -> None:
    room, _model = _ready_room_model(db_session, project)
    observed_at = datetime(2026, 8, 20, 17, 0, tzinfo=timezone.utc)

    object_result = ingest_hive_observations(
        db_session,
        project_id=project.id,
        observations=[
            HiveObservation(
                entity_key="mug-1",
                observer="camera-1",
                observed_at=observed_at,
                object_class="mug",
                x=320,
                y=240,
                confidence=0.91,
                local_id="camera-1/t/1",
                resolution_reason="fixture identity assignment",
                resolution_is_new=True,
                extent_px=100,
                spatial_frame_entity_id=room.id,
                local_x_m=1.25,
                local_y_m=0.5,
                local_z_m=0.8,
                width_m=0.09,
                depth_m=0.08,
                height_m=0.11,
            )
        ],
        actor_id=project.owner_id,
    )
    sensor_result = ingest_sensor_heartbeats(
        db_session,
        project_id=project.id,
        heartbeats=[
            SensorHeartbeat(
                observer="camera-1",
                reported_at=observed_at,
                spatial_frame_entity_id=room.id,
                local_x_m=-1.0,
                local_y_m=2.0,
                local_z_m=1.8,
                outbox_pending=4,
                outbox_oldest_age_seconds=9.5,
                broker_connected=False,
            )
        ],
        actor_id=project.owner_id,
    )

    transforms = list(db_session.exec(select(SpatialFrameTransform)).all())
    geometries = list(db_session.exec(select(SiteModelEntityGeometry)).all())
    assert object_result.spatial_projection_count == 1
    assert sensor_result.spatial_projection_count == 1
    assert len(transforms) == 2
    assert {(row.x_m, row.y_m, row.z_m) for row in transforms} == {
        (1.25, 0.5, 0.8),
        (-1.0, 2.0, 1.8),
    }
    entities = list(
        db_session.exec(
            select(Entity).where(col(Entity.entity_type).in_({"hive_object", "hive_sensor"}))
        ).all()
    )
    assert len(entities) == 2
    object_entity = next(entity for entity in entities if entity.entity_type == "hive_object")
    object_geometry = next(row for row in geometries if row.entity_id == object_entity.id)
    assert (
        object_geometry.width_m,
        object_geometry.depth_m,
        object_geometry.height_m,
    ) == (0.09, 0.08, 0.11)
    for entity in entities:
        assert "spatial_frame_entity_id" not in entity.properties
        assert "local_x_m" not in entity.properties
        assert "local_y_m" not in entity.properties
        assert "local_z_m" not in entity.properties


def test_nested_frames_resolve_to_the_room_and_cycles_are_rejected(
    db_session: Session,
    project: Project,
) -> None:
    room, model = _ready_room_model(db_session, project)
    source_id = uuid.uuid4()
    run, envelope = start_projection_run(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.ENTITY,
        source_asset_id=source_id,
        trigger_kind="test",
        projector_id="test_frames",
        write_scope=f"test:{source_id}",
    )
    sensor = create_entity(
        db_session,
        project.id,
        "hive_sensor",
        "Moving camera",
        projection_envelope=envelope,
    )
    detected = create_entity(
        db_session,
        project.id,
        "hive_object",
        "Camera-relative object",
        projection_envelope=envelope,
    )
    anchor = create_entity(
        db_session,
        project.id,
        "hive_sensor",
        "Static anchor",
        projection_envelope=envelope,
    )
    place_entity(
        db_session,
        model=model,
        entity=sensor,
        x_m=2,
        y_m=0,
        z_m=1,
        observed_at=None,
        orientation_degrees=(0, 0, 90),
        projection_envelope=envelope,
    )
    place_entity(
        db_session,
        model=model,
        entity=anchor,
        x_m=4,
        y_m=0,
        z_m=2,
        observed_at=None,
        projection_envelope=envelope,
    )
    place_entity(
        db_session,
        model=model,
        entity=detected,
        parent_frame=sensor,
        x_m=1,
        y_m=0,
        z_m=0,
        observed_at=None,
        projection_envelope=envelope,
    )
    resolved = resolve_frame_poses(
        latest_frame_transforms(db_session, model=model, as_of=datetime.now(timezone.utc)),
        root_entity_id=room.id,
    )

    assert resolved[detected.id].pose.position == pytest.approx((2, 1, 1))
    assert resolved[detected.id].frame_path == (detected.id, sensor.id, room.id)
    with pytest.raises(ValueError, match="cycle"):
        set_frame_transform(
            db_session,
            model=model,
            child=sensor,
            parent=detected,
            position_m=(0, 0, 0),
            observed_at=None,
            projection_envelope=envelope,
        )
    with pytest.raises(ValueError, match="static frame parent is immutable"):
        set_frame_transform(
            db_session,
            model=model,
            child=sensor,
            parent=anchor,
            position_m=(0, 0, 0),
            observed_at=None,
            projection_envelope=envelope,
        )
    complete_projection_run(db_session, run)


def test_glb_geometry_is_snapshotted_once_per_entity_and_model(
    db_session: Session,
    project: Project,
    app: Any,
) -> None:
    del app  # Configures the shared session factory used by storage metering.
    _room, model = _ready_room_model(db_session, project)
    source_id = uuid.uuid4()
    run, envelope = start_projection_run(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.FILE,
        source_asset_id=source_id,
        trigger_kind="test",
        projector_id="test_geometry",
        write_scope=f"test:{source_id}",
    )
    entity = create_entity(
        db_session,
        project.id,
        "furniture",
        "Mesh sofa",
        projection_envelope=envelope,
    )
    payload = _glb(boxes=[(0, 0, 0, 2.0, 0.8, 0.7)])
    source = create_file_asset(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        created_by=project.owner_id,
        data=payload,
        filename="sofa.glb",
        content_type="model/gltf-binary",
    )

    geometry = bind_glb_geometry(
        db_session,
        model=model,
        entity=entity,
        source_file=source,
        projection_envelope=envelope,
    )

    assert geometry.geometry_kind == "glb"
    assert geometry.source_content_hash == source.content_hash
    assert geometry.storage_path is not None
    assert geometry.bounds_center_x_m == pytest.approx(0.0)
    assert geometry.bounds_center_y_m == pytest.approx(-0.35)
    assert geometry.bounds_center_z_m == pytest.approx(0.0)
    assert geometry.bounds_width_m == pytest.approx(2.0)
    assert geometry.bounds_depth_m == pytest.approx(0.7)
    assert geometry.bounds_height_m == pytest.approx(0.8)
    assert get_object_storage().get(f"site-models/{model.id}/{geometry.storage_path}") == payload
    assert (
        bind_glb_geometry(
            db_session,
            model=model,
            entity=entity,
            source_file=source,
            projection_envelope=envelope,
        ).id
        == geometry.id
    )
    complete_projection_run(db_session, run)
