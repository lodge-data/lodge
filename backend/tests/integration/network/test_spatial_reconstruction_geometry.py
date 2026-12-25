from __future__ import annotations

import uuid
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, col, select

from backend.api.network import site_model_spatial as spatial_api
from backend.core.files import persistence as file_persistence
from backend.core.files.persistence import create_file_asset
from backend.core.middleware.tenant_context import tenant_scope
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
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.object_storage import get_object_storage
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.object_storage.tenant_scoped import TenantScopedBackend
from backend.modules.ontology.projection.contract import (
    complete_projection_run,
    start_projection_run,
)
from backend.modules.ontology.spatial import geometry as spatial_geometry
from backend.modules.ontology.spatial.geometry import bind_glb_geometry
from backend.scripts.seeds.seed_site_model_demo import _glb


def _ready_room_model(db_session: Session, project: Project) -> SiteModelVersion:
    run, envelope = start_projection_run(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.ENTITY,
        source_asset_id=uuid.uuid4(),
        trigger_kind="test",
        projector_id="test_entities",
        write_scope=f"test:{uuid.uuid4()}",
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
    return model


def test_reconstruction_revision_binds_inherited_governed_glb_geometry(
    db_session: Session,
    project: Project,
) -> None:
    source_model = _ready_room_model(db_session, project)
    payload = _glb(boxes=[(0, 0, 0, 1.8, 0.7, 0.9)])
    geometry_file = create_file_asset(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        created_by=project.owner_id,
        data=payload,
        filename="measured-counter.glb",
        content_type="model/gltf-binary",
    )
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"mesh-reconstruction-{uuid.uuid4().hex[:8]}",
        clock_at=datetime.now(timezone.utc),
    )
    db_session.add(branch)
    db_session.commit()
    db_session.refresh(source_model)
    geometry_file_id = geometry_file.id

    with project_branch_scope(branch.id):
        run, envelope = start_projection_run(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            source_asset_kind=AssetKind.ENTITY,
            source_asset_id=uuid.uuid4(),
            trigger_kind="test",
            projector_id="test_reconstruction_mesh",
            write_scope=f"test:{uuid.uuid4()}",
        )
        reconstructed = create_entity(
            db_session,
            project.id,
            "counter",
            "Measured counter",
            projection_envelope=envelope,
        )
        camera = create_entity(
            db_session,
            project.id,
            "part",
            "Camera module",
            projection_envelope=envelope,
        )
        complete_projection_run(db_session, run)
        revision = create_reconstruction_revision(
            db_session,
            project_id=project.id,
            source=source_model,
            revision_name="Measured reconstruction",
            specs=[
                {
                    "entity_id": str(reconstructed.id),
                    "name": reconstructed.canonical_name,
                    "position_m": [1.0, 2.0, 0.45],
                    "geometry_file_id": str(geometry_file_id),
                    "visual_node_bindings": [
                        {"entity_id": str(camera.id), "node_path": ["node_0"]}
                    ],
                    "render_mode": "reconstruction_only",
                    "confidence": 0.91,
                    "evidence": "Mesh reconstructed from calibrated observations.",
                }
            ],
            actor_id=None,
            trigger_kind="test",
            projector_id="test_reconstruction_mesh",
        )

        geometry = db_session.exec(
            select(SiteModelEntityGeometry).where(
                col(SiteModelEntityGeometry.site_model_id) == revision.id
            )
        ).one()
        transform = db_session.exec(
            select(SpatialFrameTransform).where(
                col(SpatialFrameTransform.site_model_id) == revision.id
            )
        ).one()
        assert geometry.geometry_kind == "glb"
        assert geometry.render_mode == "reconstruction_only"
        assert geometry.source_file_id == geometry_file_id
        assert geometry.source_content_hash == geometry_file.content_hash
        assert geometry.visual_node_bindings == [
            {"entity_id": str(camera.id), "node_path": ["node_0"]}
        ]
        assert geometry.visual_node_frames == [
            {
                "entity_id": str(camera.id),
                "node_path": ["node_0"],
                "local_position_m": [0.0, 0.0, 0.0],
                "local_orientation_quaternion": pytest.approx(
                    [2**-0.5, 0.0, 0.0, 2**-0.5]
                ),
            }
        ]
        assert (
            get_object_storage().get(f"site-models/{revision.id}/{geometry.storage_path}")
            == payload
        )
        assert (transform.x_m, transform.y_m, transform.z_m) == (1.0, 2.0, 0.45)


def test_reconstruction_revision_endpoint_binds_governed_glb_geometry(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    observed_at = datetime(2026, 8, 21, 18, 45, tzinfo=timezone.utc)
    working_storage = LocalFilesystemBackend(
        tmp_path / "working", signing_secret="test-signing-secret-32-chars"
    )
    monkeypatch.setattr(file_persistence, "get_object_storage", lambda: working_storage)
    monkeypatch.setattr(spatial_geometry, "get_object_storage", lambda: working_storage)
    source_model = _ready_room_model(db_session, project)
    payload = _glb(boxes=[(0, 0, 0, 1.8, 0.7, 0.9)])
    geometry_file = create_file_asset(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        created_by=project.owner_id,
        data=payload,
        filename="endpoint-counter.glb",
        content_type="model/gltf-binary",
    )
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"endpoint-reconstruction-{uuid.uuid4().hex[:8]}",
        clock_at=datetime.now(timezone.utc),
    )
    db_session.add(branch)
    db_session.commit()
    with project_branch_scope(branch.id):
        run, envelope = start_projection_run(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            source_asset_kind=AssetKind.ENTITY,
            source_asset_id=uuid.uuid4(),
            trigger_kind="test",
            projector_id="test_reconstruction_endpoint",
            write_scope=f"test:{uuid.uuid4()}",
        )
        counter = create_entity(
            db_session,
            project.id,
            "counter",
            "Measured endpoint counter",
            projection_envelope=envelope,
        )
        camera = create_entity(
            db_session,
            project.id,
            "part",
            "Endpoint camera module",
            projection_envelope=envelope,
        )
        complete_projection_run(db_session, run)
        db_session.commit()
        counter_id = counter.id
        camera_id = camera.id
    geometry_file_id = geometry_file.id

    response = admin_client.post(
        f"/api/network/site-models/{source_model.id}/reconstruction-revisions",
        headers={"X-Lodge-Branch-Id": str(branch.id)},
        json={
            "revision_name": "Endpoint reconstruction",
            "observed_at": observed_at.isoformat(),
            "entities": [
                {
                    "entity_id": str(counter_id),
                    "name": "Measured endpoint counter",
                    "position_m": [1.0, 2.0, 0.45],
                    "geometry_file_id": str(geometry_file_id),
                    "visual_node_bindings": [
                        {"entity_id": str(camera_id), "node_path": ["node_0"]}
                    ],
                    "confidence": 0.91,
                    "evidence": "Mesh reconstructed from calibrated observations.",
                }
            ],
        },
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["entity_count"] == 1
    assert body["observed_at"] == observed_at.isoformat().replace("+00:00", "Z")
    with project_branch_scope(branch.id):
        revision = db_session.get(SiteModelVersion, uuid.UUID(body["id"]))
        assert revision is not None
        assert revision.observed_at == observed_at
        placement = db_session.exec(
            select(SpatialFrameTransform).where(
                col(SpatialFrameTransform.site_model_id) == revision.id
            )
        ).one()
        assert placement.observed_at == observed_at
        geometry = db_session.exec(
            select(SiteModelEntityGeometry).where(
                col(SiteModelEntityGeometry.site_model_id) == uuid.UUID(body["id"])
            )
        ).one()
        assert geometry.entity_id == counter_id
        assert geometry.source_file_id == geometry_file_id
        assert geometry.storage_path is not None
        assert geometry.visual_node_bindings == [
            {"entity_id": str(camera_id), "node_path": ["node_0"]}
        ]
        assert geometry.visual_node_frames == [
            {
                "entity_id": str(camera_id),
                "node_path": ["node_0"],
                "local_position_m": [0.0, 0.0, 0.0],
                "local_orientation_quaternion": pytest.approx(
                    [2**-0.5, 0.0, 0.0, 2**-0.5]
                ),
            }
        ]

    placements = admin_client.get(
        f"/api/network/site-models/{revision.id}/placements",
        headers={"X-Lodge-Branch-Id": str(branch.id)},
    )
    assert placements.status_code == 200, placements.text
    assert placements.json()["placements"][0]["geometry"]["visual_node_bindings"] == [
        {"entity_id": str(camera_id), "node_path": ["node_0"]}
    ]
    # A revision re-binds GLB geometry by file, so a reader that cannot see the
    # source file cannot write the model back without dropping its geometry.
    assert placements.json()["placements"][0]["geometry"]["source_file_id"] == str(
        geometry_file_id
    )
    assert placements.json()["placements"][0]["assurance"] == {
        "status": "accepted_unlocated",
        "geometry_fidelity": "source_geometry",
        "geometry_review_status": "accepted",
        "placement_review_status": "accepted",
        "placement_evidence": "projection_only",
    }

    assert project.tenant_id is not None
    storage = TenantScopedBackend(
        LocalFilesystemBackend(
            tmp_path / "scoped", signing_secret="test-signing-secret-32-chars"
        )
    )
    with tenant_scope(project.tenant_id):
        storage.put(f"site-models/{revision.id}/{geometry.storage_path}", payload)
    monkeypatch.setattr(spatial_api, "get_object_storage", lambda: storage)

    content = admin_client.get(
        f"/api/network/site-models/{project.id}/{revision.id}/"
        f"entity-geometries/{geometry.id}/content",
        headers={"X-Lodge-Branch-Id": str(branch.id)},
    )

    assert content.status_code == 200, content.text
    assert content.content == payload


def test_branch_reconstruction_reuses_inherited_entities_and_binds_root_geometry(
    db_session: Session,
    project: Project,
) -> None:
    source_model = _ready_room_model(db_session, project)
    root = db_session.get(Entity, source_model.facility_entity_id)
    assert root is not None
    run, envelope = start_projection_run(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.ENTITY,
        source_asset_id=uuid.uuid4(),
        trigger_kind="test",
        projector_id="test_inherited_reconstruction_entity",
        write_scope=f"test:{uuid.uuid4()}",
    )
    inherited_object = create_entity(
        db_session,
        project.id,
        "furniture",
        "Inherited counter",
        projection_envelope=envelope,
    )
    complete_projection_run(db_session, run)
    root_file = create_file_asset(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        created_by=project.owner_id,
        data=_glb(boxes=[(0, 0, 0, 4.0, 4.0, 2.5)]),
        filename="room-shell.glb",
        content_type="model/gltf-binary",
    )
    object_file = create_file_asset(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        created_by=project.owner_id,
        data=_glb(boxes=[(0, 0, 0, 1.0, 0.5, 0.9)]),
        filename="counter.glb",
        content_type="model/gltf-binary",
    )
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"inherited-reconstruction-{uuid.uuid4().hex[:8]}",
        clock_at=datetime.now(timezone.utc),
    )
    db_session.add(branch)
    db_session.commit()
    db_session.refresh(source_model)
    db_session.refresh(root)
    db_session.refresh(inherited_object)
    db_session.refresh(root_file)
    db_session.refresh(object_file)
    root_id = root.id
    object_id = inherited_object.id

    with project_branch_scope(branch.id):
        revision = create_reconstruction_revision(
            db_session,
            project_id=project.id,
            source=source_model,
            revision_name="Inherited entity reconstruction",
            specs=[
                {
                    "entity_id": str(root_id),
                    "name": root.canonical_name,
                    "position_m": [0.0, 0.0, 0.0],
                    "geometry_file_id": str(root_file.id),
                    "confidence": 0.95,
                    "evidence": "Measured room shell",
                },
                {
                    "entity_id": str(object_id),
                    "name": inherited_object.canonical_name,
                    "position_m": [1.0, 0.0, 0.0],
                    "geometry_file_id": str(object_file.id),
                    "confidence": 0.9,
                    "evidence": "Measured counter",
                },
            ],
            actor_id=None,
            trigger_kind="test",
            projector_id="test_inherited_reconstruction",
        )

        geometries = db_session.exec(
            select(SiteModelEntityGeometry).where(
                col(SiteModelEntityGeometry.site_model_id) == revision.id
            )
        ).all()
        transform = db_session.exec(
            select(SpatialFrameTransform).where(
                col(SpatialFrameTransform.site_model_id) == revision.id
            )
        ).one()

    assert revision.facility_entity_id != root_id
    assert {row.entity_id for row in geometries} == {
        revision.facility_entity_id,
        transform.child_entity_id,
    }
    assert transform.parent_entity_id == revision.facility_entity_id
    assert transform.child_entity_id != object_id
    assert db_session.get(Entity, root_id) is not None
    assert db_session.get(Entity, object_id) is not None


def test_glb_geometry_rejects_bytes_that_drift_from_the_file_hash(
    db_session: Session,
    project: Project,
) -> None:
    model = _ready_room_model(db_session, project)
    run, envelope = start_projection_run(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.FILE,
        source_asset_id=uuid.uuid4(),
        trigger_kind="test",
        projector_id="test_geometry_integrity",
        write_scope=f"test:{uuid.uuid4()}",
    )
    entity = create_entity(
        db_session,
        project.id,
        "furniture",
        "Integrity checked mesh",
        projection_envelope=envelope,
    )
    source = create_file_asset(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        created_by=project.owner_id,
        data=_glb(boxes=[(0, 0, 0, 1.0, 1.0, 1.0)]),
        filename="integrity.glb",
        content_type="model/gltf-binary",
    )
    get_object_storage().put(
        source.blob_key,
        _glb(boxes=[(0, 0, 0, 2.0, 2.0, 2.0)]),
        content_type="model/gltf-binary",
    )

    with pytest.raises(ValueError, match="immutable hash"):
        bind_glb_geometry(
            db_session,
            model=model,
            entity=entity,
            source_file=source,
            projection_envelope=envelope,
        )

    assert db_session.exec(select(SiteModelEntityGeometry)).all() == []


def test_failed_multi_entity_reconstruction_removes_copied_geometry(
    db_session: Session,
    project: Project,
) -> None:
    source_model = _ready_room_model(db_session, project)
    payload = _glb(boxes=[(0, 0, 0, 1.0, 1.0, 1.0)])
    valid_file = create_file_asset(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        created_by=project.owner_id,
        data=payload,
        filename="valid.glb",
        content_type="model/gltf-binary",
    )
    tampered_file = create_file_asset(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        created_by=project.owner_id,
        data=payload,
        filename="tampered.glb",
        content_type="model/gltf-binary",
    )
    get_object_storage().put(
        tampered_file.blob_key,
        _glb(boxes=[(0, 0, 0, 2.0, 2.0, 2.0)]),
        content_type="model/gltf-binary",
    )
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"failed-reconstruction-{uuid.uuid4().hex[:8]}",
        clock_at=datetime.now(timezone.utc),
    )
    db_session.add(branch)
    db_session.commit()
    db_session.refresh(source_model)
    valid_file_id = valid_file.id
    tampered_file_id = tampered_file.id

    with project_branch_scope(branch.id):
        run, envelope = start_projection_run(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            source_asset_kind=AssetKind.ENTITY,
            source_asset_id=uuid.uuid4(),
            trigger_kind="test",
            projector_id="test_reconstruction_cleanup",
            write_scope=f"test:{uuid.uuid4()}",
        )
        entities = [
            create_entity(
                db_session,
                project.id,
                "furniture",
                name,
                projection_envelope=envelope,
            )
            for name in ("Valid mesh", "Tampered mesh")
        ]
        complete_projection_run(db_session, run)

        stored_before = set(get_object_storage().list("site-models/"))
        with pytest.raises(ValueError, match="immutable hash"):
            create_reconstruction_revision(
                db_session,
                project_id=project.id,
                source=source_model,
                revision_name="Rejected reconstruction",
                specs=[
                    {
                        "entity_id": str(entity.id),
                        "name": entity.canonical_name,
                        "position_m": [float(index), 0.0, 0.0],
                        "geometry_file_id": str(file_id),
                        "confidence": 0.9,
                        "evidence": "test",
                    }
                    for index, (entity, file_id) in enumerate(
                        zip(entities, (valid_file_id, tampered_file_id), strict=True)
                    )
                ],
                actor_id=None,
                trigger_kind="test",
                projector_id="test_reconstruction_cleanup",
            )

        assert db_session.exec(
            select(SiteModelVersion).where(col(SiteModelVersion.name) == "Rejected reconstruction")
        ).first() is None
        assert set(get_object_storage().list("site-models/")) == stored_before
