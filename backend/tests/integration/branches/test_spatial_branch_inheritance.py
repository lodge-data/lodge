from __future__ import annotations

import uuid
from datetime import datetime, timezone
from pathlib import Path

from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.api.network import site_model_spatial as spatial_api
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import project_branch_scope
from backend.core.ontology.registry.core import create_entity
from backend.core.spatial.reconstruction import create_reconstruction_revision
from backend.core.spatial.site_model_scope import site_model_child_query, visible_site_model_query
from backend.models.file_asset import FileAsset
from backend.models.knowledge.site_models import SiteModelEntityGeometry
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.object_storage.tenant_scoped import TenantScopedBackend
from backend.modules.ontology.projection.contract import (
    complete_projection_run,
    start_projection_run,
)
from backend.modules.ontology.spatial.beliefs import current_frame_beliefs
from backend.scripts.seeds.seed_site_model_demo import _glb
from backend.tests.integration.network.test_spatial_reconstruction_geometry import _ready_room_model


def test_branch_reads_inherited_main_reconstruction(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch,
    tmp_path: Path,
) -> None:
    source_model = _ready_room_model(db_session, project)
    payload = _glb(boxes=[(0, 0, 0, 0.5, 0.2, 0.5)])
    run, envelope = start_projection_run(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.ENTITY,
        source_asset_id=uuid.uuid4(),
        trigger_kind="test",
        projector_id="test_inherited_reconstruction",
        write_scope=f"test:{uuid.uuid4()}",
    )
    component = create_entity(
        db_session,
        project.id,
        "engineering_part",
        "Inherited wheel",
        projection_envelope=envelope,
    )
    complete_projection_run(db_session, run)
    revision = create_reconstruction_revision(
        db_session,
        project_id=project.id,
        source=source_model,
        revision_name="Main reconstruction",
        specs=[
            {
                "entity_id": str(component.id),
                "name": component.canonical_name,
                "position_m": [1.0, 0.0, 0.5],
                "dimensions_m": [0.5, 0.2, 0.5],
                "confidence": 0.9,
                "evidence": "Measured production assembly geometry.",
            }
        ],
        actor_id=project.owner_id,
        trigger_kind="test",
        projector_id="test_inherited_reconstruction",
    )
    geometry = db_session.exec(
        site_model_child_query(SiteModelEntityGeometry, model=revision)
    ).one()
    geometry_file = FileAsset(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Inherited wheel geometry",
        filename="inherited-wheel.glb",
        content_type="model/gltf-binary",
        size_bytes=len(payload),
        blob_key="tests/inherited-wheel.glb",
        content_hash="1" * 64,
    )
    db_session.add(geometry_file)
    db_session.flush()
    geometry.geometry_kind = "glb"
    geometry.source_file_id = geometry_file.id
    geometry.source_content_hash = geometry_file.content_hash
    geometry.storage_path = f"entities/{geometry.id}.glb"
    geometry.width_m = None
    geometry.depth_m = None
    geometry.height_m = None
    db_session.add(geometry)
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"inspect-main-reconstruction-{uuid.uuid4().hex[:8]}",
        clock_at=datetime.now(timezone.utc),
    )
    revision_id = revision.id
    component_id = component.id
    db_session.add(branch)
    db_session.commit()

    with project_branch_scope(branch.id):
        inherited_model = db_session.exec(visible_site_model_query(revision_id)).one()
        inherited_geometries = db_session.exec(
            site_model_child_query(SiteModelEntityGeometry, model=inherited_model)
        ).all()
        inherited_beliefs = current_frame_beliefs(
            db_session,
            model=inherited_model,
            as_of=datetime.now(timezone.utc),
        )
        assert len(inherited_geometries) == 1
        assert len(inherited_beliefs.transforms) == 1

    geometry = inherited_geometries[0]
    assert project.tenant_id is not None
    assert geometry.storage_path is not None
    storage = TenantScopedBackend(
        LocalFilesystemBackend(
            tmp_path / "scoped", signing_secret="test-signing-secret-32-chars"
        )
    )
    with tenant_scope(project.tenant_id):
        storage.put(f"site-models/{revision_id}/{geometry.storage_path}", payload)
    monkeypatch.setattr(spatial_api, "get_object_storage", lambda: storage)

    headers = {"X-Lodge-Branch-Id": str(branch.id)}
    placements = admin_client.get(
        f"/api/network/site-models/{revision_id}/placements",
        headers=headers,
    )

    assert placements.status_code == 200, placements.text
    assert [row["canonical_name"] for row in placements.json()["placements"]] == [
        "Inherited wheel"
    ]

    belief = admin_client.get(
        f"/api/network/site-models/{revision_id}/entities/{component_id}/spatial-belief",
        headers=headers,
    )
    assert belief.status_code == 200, belief.text
    assert belief.json()["entity_id"] == str(component_id)
    assert belief.json()["selected_transform_id"] is not None

    content = admin_client.get(
        f"/api/network/site-models/{project.id}/{revision_id}/"
        f"entity-geometries/{geometry.id}/content",
        headers=headers,
    )
    assert content.status_code == 200, content.text
    assert content.content == payload
