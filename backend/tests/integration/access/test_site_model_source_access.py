"""Site-model bytes follow their source files, and site-model writes need entity write.

A site model's tiles and entity meshes are validated copies of uploaded files,
so serving them discloses those files. Binding a file as geometry releases its
mesh to every reader of the entity, which is an export of the file. Creating,
activating, deactivating or reconstructing a site model changes the entity it
models, so the entity's write rules apply.
"""

from __future__ import annotations

import io
import uuid
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, col, select

from backend.api.network import site_model_spatial as spatial_api
from backend.api.network import site_models as site_models_api
from backend.core.files import persistence as file_persistence
from backend.core.files.persistence import create_file_asset
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import project_branch_scope
from backend.core.ontology.registry.core import create_entity
from backend.core.spatial.reconstruction import create_reconstruction_revision
from backend.models.knowledge.site_models import SiteModelEntityGeometry, SiteModelVersion
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.object_storage.tenant_scoped import TenantScopedBackend
from backend.modules.ontology.geo.site_model_archive import site_model_object_key
from backend.modules.ontology.projection.contract import (
    complete_projection_run,
    start_projection_run,
)
from backend.modules.ontology.spatial import geometry as spatial_geometry
from backend.scripts.seeds.seed_site_model_demo import _glb
from backend.tests.integration.network.test_spatial_reconstruction_geometry import _ready_room_model
from backend.tests.support.guest_access import (
    define_dimension,
    restrict_operation,
    restrict_record,
)

pytestmark = pytest.mark.integration

_SECRET_TILESET = b'{"asset": {"version": "1.1"}, "secret": "restricted plant layout"}'


def _scoped_storage(tmp_path: Path) -> TenantScopedBackend:
    return TenantScopedBackend(
        LocalFilesystemBackend(tmp_path / "scoped", signing_secret="test-signing-secret-32-chars")
    )


def _new_entity(db_session: Session, project: Project, entity_type: str, name: str):
    run, envelope = start_projection_run(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.ENTITY,
        source_asset_id=uuid.uuid4(),
        trigger_kind="test",
        projector_id="test_site_model_source_access",
        write_scope=f"test:{uuid.uuid4()}",
    )
    entity = create_entity(db_session, project.id, entity_type, name, projection_envelope=envelope)
    complete_projection_run(db_session, run)
    return entity


def _branch(db_session: Session, project: Project) -> ProjectBranch:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"site-model-access-{uuid.uuid4().hex[:8]}",
        clock_at=datetime.now(timezone.utc),
    )
    db_session.add(branch)
    db_session.commit()
    return branch


def test_site_model_tiles_are_withheld_from_a_reader_of_the_entity_but_not_its_file(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    model = _ready_room_model(db_session, project)
    db_session.commit()
    storage = _scoped_storage(tmp_path)
    assert project.tenant_id is not None
    with tenant_scope(project.tenant_id):
        storage.put(site_model_object_key(model.id, "tileset.json"), _SECRET_TILESET)
    monkeypatch.setattr(site_models_api, "get_object_storage", lambda: storage)
    url = f"/api/network/site-models/{project.id}/{model.id}/assets/tileset.json"

    served = admin_client.get(url)
    assert served.status_code == 200, served.text
    assert served.content == _SECRET_TILESET

    defined = define_dimension(db_session, project, "team", ["staff"])
    restrict_record(db_session, defined, "files", model.source_file_id, "staff")
    db_session.commit()

    withheld = admin_client.get(url)
    assert withheld.status_code == 404, withheld.text
    assert b"restricted plant layout" not in withheld.content


def _reconstructed_geometry(
    db_session: Session, project: Project, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID, ProjectBranch, bytes]:
    working = LocalFilesystemBackend(
        tmp_path / "working", signing_secret="test-signing-secret-32-chars"
    )
    monkeypatch.setattr(file_persistence, "get_object_storage", lambda: working)
    monkeypatch.setattr(spatial_geometry, "get_object_storage", lambda: working)
    source_model = _ready_room_model(db_session, project)
    payload = _glb(boxes=[(0, 0, 0, 1.8, 0.7, 0.9)])
    geometry_file = create_file_asset(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        created_by=project.owner_id,
        data=payload,
        filename="restricted-counter.glb",
        content_type="model/gltf-binary",
    )
    branch = _branch(db_session, project)
    db_session.refresh(source_model)
    geometry_file_id = geometry_file.id
    with project_branch_scope(branch.id):
        counter = _new_entity(db_session, project, "counter", "Restricted counter")
        revision = create_reconstruction_revision(
            db_session,
            project_id=project.id,
            source=source_model,
            revision_name="Restricted reconstruction",
            specs=[
                {
                    "entity_id": str(counter.id),
                    "name": counter.canonical_name,
                    "position_m": [1.0, 2.0, 0.45],
                    "geometry_file_id": str(geometry_file_id),
                    "confidence": 0.9,
                    "evidence": "Measured.",
                }
            ],
            actor_id=None,
            trigger_kind="test",
            projector_id="test_site_model_source_access",
        )
        geometry = db_session.exec(
            select(SiteModelEntityGeometry).where(
                col(SiteModelEntityGeometry.site_model_id) == revision.id
            )
        ).one()
        db_session.commit()
        ids = (revision.id, geometry.id, geometry.storage_path, geometry.source_file_id)
    storage = _scoped_storage(tmp_path)
    assert project.tenant_id is not None
    with tenant_scope(project.tenant_id):
        storage.put(f"site-models/{ids[0]}/{ids[2]}", payload)
    monkeypatch.setattr(spatial_api, "get_object_storage", lambda: storage)
    return ids[0], ids[1], ids[3], branch, payload


def test_entity_geometry_bytes_are_withheld_from_a_reader_who_cannot_read_the_mesh_file(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    revision_id, geometry_id, mesh_file_id, branch, payload = _reconstructed_geometry(
        db_session, project, tmp_path, monkeypatch
    )
    url = (
        f"/api/network/site-models/{project.id}/{revision_id}/"
        f"entity-geometries/{geometry_id}/content"
    )
    headers = {"X-Lodge-Branch-Id": str(branch.id)}
    served = admin_client.get(url, headers=headers)
    assert served.status_code == 200, served.text
    assert served.content == payload

    defined = define_dimension(db_session, project, "team", ["staff"])
    restrict_record(db_session, defined, "files", mesh_file_id, "staff")
    db_session.commit()

    withheld = admin_client.get(url, headers=headers)
    assert withheld.status_code == 404, withheld.text
    assert withheld.content != payload


def _reconstruction_body(entity_id: uuid.UUID, geometry_file_id: uuid.UUID) -> dict:
    return {
        "revision_name": "Bind a mesh",
        "entities": [
            {
                "entity_id": str(entity_id),
                "name": "Counter",
                "position_m": [1.0, 2.0, 0.45],
                "geometry_file_id": str(geometry_file_id),
                "confidence": 0.9,
                "evidence": "Measured.",
            }
        ],
    }


def test_binding_a_file_as_geometry_requires_exporting_it(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    working = LocalFilesystemBackend(
        tmp_path / "working", signing_secret="test-signing-secret-32-chars"
    )
    monkeypatch.setattr(file_persistence, "get_object_storage", lambda: working)
    monkeypatch.setattr(spatial_geometry, "get_object_storage", lambda: working)
    source_model = _ready_room_model(db_session, project)
    geometry_file = create_file_asset(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        created_by=project.owner_id,
        data=_glb(boxes=[(0, 0, 0, 1.8, 0.7, 0.9)]),
        filename="export-restricted.glb",
        content_type="model/gltf-binary",
    )
    branch = _branch(db_session, project)
    with project_branch_scope(branch.id):
        counter = _new_entity(db_session, project, "counter", "Counter")
        db_session.commit()
        counter_id = counter.id
    geometry_file_id = geometry_file.id
    source_model_id = source_model.id
    defined = define_dimension(db_session, project, "release", ["outside"])
    restrict_operation(db_session, defined, "file", geometry_file_id, "export", "outside")
    db_session.commit()

    refused = admin_client.post(
        f"/api/network/site-models/{source_model_id}/reconstruction-revisions",
        headers={"X-Lodge-Branch-Id": str(branch.id)},
        json=_reconstruction_body(counter_id, geometry_file_id),
    )

    assert refused.status_code == 403, refused.text
    with project_branch_scope(branch.id):
        bound = db_session.exec(
            select(SiteModelEntityGeometry).where(
                col(SiteModelEntityGeometry.source_file_id) == geometry_file_id
            )
        ).all()
    assert bound == []


def test_site_model_changes_require_write_on_the_modelled_entity(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    model = _ready_room_model(db_session, project)
    model.activated_at = None
    db_session.add(model)
    db_session.commit()
    model_id = model.id
    facility_id = model.facility_entity_id
    defined = define_dimension(db_session, project, "editors", ["maintainers"])
    restrict_operation(db_session, defined, "entity", facility_id, "write", "maintainers")
    db_session.commit()

    # Reads stay open: the restriction is on writes only.
    listed = admin_client.get(f"/api/network/site-models/{project.id}")
    assert listed.status_code == 200, listed.text
    assert [item["id"] for item in listed.json()["models"]] == [str(model_id)]

    activated = admin_client.post(f"/api/network/site-models/{model_id}/activate")
    assert activated.status_code == 404, activated.text
    deactivated = admin_client.post(f"/api/network/site-models/{model_id}/deactivate")
    assert deactivated.status_code == 404, deactivated.text
    created = admin_client.post(
        f"/api/network/site-models/{project.id}",
        data={"facility_entity_id": str(facility_id), "name": "Replacement model"},
        files={"source": ("plant.glb", io.BytesIO(b"glTF-binary"), "model/gltf-binary")},
    )
    assert created.status_code == 404, created.text

    db_session.expire_all()
    stored = db_session.get(SiteModelVersion, model_id)
    assert stored is not None and stored.activated_at is None
    versions = db_session.exec(
        select(SiteModelVersion).where(col(SiteModelVersion.facility_entity_id) == facility_id)
    ).all()
    assert [row.id for row in versions] == [model_id]


def test_reconstruction_requires_write_on_every_entity_it_places(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    source_model = _ready_room_model(db_session, project)
    branch = _branch(db_session, project)
    with project_branch_scope(branch.id):
        counter = _new_entity(db_session, project, "counter", "Locked counter")
        db_session.commit()
        counter_id = counter.id
    source_model_id = source_model.id
    defined = define_dimension(db_session, project, "editors", ["maintainers"])
    with project_branch_scope(branch.id):
        restrict_operation(db_session, defined, "entity", counter_id, "write", "maintainers")
        db_session.commit()

    refused = admin_client.post(
        f"/api/network/site-models/{source_model_id}/reconstruction-revisions",
        headers={"X-Lodge-Branch-Id": str(branch.id)},
        json={
            "revision_name": "Move a locked counter",
            "entities": [
                {
                    "entity_id": str(counter_id),
                    "name": "Locked counter",
                    "position_m": [1.0, 2.0, 0.45],
                    "dimensions_m": [1.0, 0.5, 0.9],
                    "confidence": 0.9,
                    "evidence": "Measured.",
                }
            ],
        },
    )

    assert refused.status_code == 404, refused.text
    with project_branch_scope(branch.id):
        revisions = db_session.exec(
            select(SiteModelVersion.id)
            .where(col(SiteModelVersion.project_id) == project.id)
            .where(col(SiteModelVersion.name) == "Move a locked counter")
        ).all()
    assert revisions == []
