"""Site models inherit from Main without allowing branch mutations of Main."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.api.network import site_models as site_models_api
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.file_asset import FileAsset
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.site_models import SiteModelVersion
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.object_storage.tenant_scoped import TenantScopedBackend
from backend.modules.ontology.geo.site_model_archive import site_model_object_key

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


@pytest.fixture
def scoped_site_model_storage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> TenantScopedBackend:
    storage = TenantScopedBackend(
        LocalFilesystemBackend(tmp_path, signing_secret="test-signing-secret-32-chars")
    )
    monkeypatch.setattr(site_models_api, "get_object_storage", lambda: storage)
    return storage


def _main_model(session: Session, project: Project) -> SiteModelVersion:
    room = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="room",
        canonical_name="Inherited room",
    )
    source = FileAsset(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Inherited scan",
        filename="room.glb",
        content_type="model/gltf-binary",
        size_bytes=1,
        blob_key="tests/inherited-room.glb",
        content_hash="0" * 64,
    )
    session.add(room)
    session.add(source)
    session.flush()
    model = SiteModelVersion(
        tenant_id=project.tenant_id,
        project_id=project.id,
        facility_entity_id=room.id,
        source_file_id=source.id,
        name="Inherited scan",
        version=1,
        source_format="glb",
        status="ready",
        manifest={"root": "model.glb", "paths": ["model.glb"]},
        activated_at=datetime.now(timezone.utc),
    )
    session.add(model)
    session.commit()
    session.refresh(model)
    return model


def _branch(session: Session, project: Project) -> ProjectBranch:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"spatial-{uuid.uuid4().hex[:8]}",
        clock_at=datetime.now(timezone.utc),
    )
    session.add(branch)
    session.commit()
    session.refresh(branch)
    return branch


def test_branch_lists_main_site_model(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    model = _main_model(db_session, project)
    branch = _branch(db_session, project)

    response = admin_client.get(
        f"/api/network/site-models/{project.id}",
        headers={"X-Lodge-Branch-Id": str(branch.id)},
    )

    assert response.status_code == 200, response.text
    models = response.json()["models"]
    assert len(models) == 1
    assert models[0]["id"] == str(model.id)
    assert models[0]["project_branch_id"] is None
    assert models[0]["asset_source_model_id"] == str(model.id)
    assert models[0]["observed_at"] == model.observed_at.isoformat().replace("+00:00", "Z")


def test_site_model_asset_read_enters_the_models_tenant_scope(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    scoped_site_model_storage: TenantScopedBackend,
) -> None:
    model = _main_model(db_session, project)
    assert project.tenant_id is not None
    payload = b"tenant-scoped model"
    with tenant_scope(project.tenant_id):
        scoped_site_model_storage.put(site_model_object_key(model.id, "model.glb"), payload)

    response = admin_client.get(
        f"/api/network/site-models/{project.id}/{model.id}/assets/model.glb"
    )

    assert response.status_code == 200, response.text
    assert response.content == payload


def test_branch_cannot_activate_inherited_main_site_model(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    model = _main_model(db_session, project)
    branch = _branch(db_session, project)

    response = admin_client.post(
        f"/api/network/site-models/{model.id}/activate",
        headers={"X-Lodge-Branch-Id": str(branch.id)},
    )

    assert response.status_code == 409, response.text
    assert response.json()["detail"] == "Create a branch revision before editing Main"


def test_branch_revision_serves_inherited_validated_assets(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    scoped_site_model_storage: TenantScopedBackend,
) -> None:
    source = _main_model(db_session, project)
    branch = _branch(db_session, project)
    revision = SiteModelVersion(
        tenant_id=project.tenant_id,
        project_id=project.id,
        project_branch_id=branch.id,
        facility_entity_id=source.facility_entity_id,
        source_file_id=source.source_file_id,
        name="Inherited scan reconstruction",
        version=1,
        source_format="glb",
        status="ready",
        manifest={
            "root": "model.glb",
            "paths": ["model.glb"],
            "asset_source_model_id": str(source.id),
        },
    )
    revision_id = revision.id
    source_id = source.id
    branch_id = branch.id
    assert project.tenant_id is not None
    with project_branch_scope(branch_id):
        db_session.add(revision)
        db_session.commit()
    payload = b"validated extracted model"
    with tenant_scope(project.tenant_id):
        scoped_site_model_storage.put(site_model_object_key(source_id, "model.glb"), payload)

    listed = admin_client.get(
        f"/api/network/site-models/{project.id}",
        headers={"X-Lodge-Branch-Id": str(branch_id)},
    )
    assert listed.status_code == 200, listed.text
    listed_revision = next(
        model for model in listed.json()["models"] if model["id"] == str(revision_id)
    )
    assert listed_revision["asset_source_model_id"] == str(source_id)

    response = admin_client.get(
        f"/api/network/site-models/{project.id}/{revision_id}/assets/model.glb",
        headers={"X-Lodge-Branch-Id": str(branch_id)},
    )

    assert response.status_code == 200, response.text
    assert response.content == payload

    with project_branch_scope(branch_id):
        stored_revision = db_session.get(SiteModelVersion, revision_id)
        assert stored_revision is not None
        stored_revision.manifest = {
            **stored_revision.manifest,
            "asset_source_model_id": str(uuid.uuid4()),
        }
        db_session.add(stored_revision)
        db_session.commit()

    unavailable = admin_client.get(
        f"/api/network/site-models/{project.id}/{revision_id}/assets/model.glb",
        headers={"X-Lodge-Branch-Id": str(branch_id)},
    )
    assert unavailable.status_code == 404

    with project_branch_scope(branch_id):
        stored_revision = db_session.get(SiteModelVersion, revision_id)
        assert stored_revision is not None
        stored_revision.manifest = {
            "root": "undeclared.glb",
            "paths": ["undeclared.glb"],
            "asset_source_model_id": str(source_id),
        }
        db_session.add(stored_revision)
        db_session.commit()

    undeclared = admin_client.get(
        f"/api/network/site-models/{project.id}/{revision_id}/assets/undeclared.glb",
        headers={"X-Lodge-Branch-Id": str(branch_id)},
    )
    assert undeclared.status_code == 404
