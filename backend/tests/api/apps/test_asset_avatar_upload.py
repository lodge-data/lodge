"""Avatar uploads write under the asset's tenant, whoever uploads.

A system administrator carries no ambient tenant; the store is tenant-scoped
and refused the write with an unscoped-access error that reached the UI as
an empty toast. The asset's project names the tenant.
"""

from __future__ import annotations

import tempfile
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.object_storage.tenant_scoped import TenantScopedBackend

# The smallest valid PNG: 1x1, one pixel.
PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000d"
    "4944415478da63f8ffff3f0300050001e2a2b2dc0000000049454e44ae426082"
)


@pytest.fixture
def scoped_storage():
    with tempfile.TemporaryDirectory() as tmp:
        backend = TenantScopedBackend(
            LocalFilesystemBackend(tmp, signing_secret="test-signing-secret-32-chars")
        )
        with patch("backend.modules.assets.avatars.get_object_storage", return_value=backend):
            yield backend


def test_system_admin_upload_lands_under_the_assets_tenant(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    scoped_storage: TenantScopedBackend,
) -> None:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Nolan Burdock",
        mention_count=1,
    )
    db_session.add(entity)
    db_session.commit()

    response = admin_client.post(
        f"/api/assets/entity/{entity.id}/avatar",
        files={"file": ("nick.png", PNG, "image/png")},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["asset_id"] == str(entity.id)
    assert body["content_type"] == "image/png"
    assert body["size_bytes"] == len(PNG)


def _person(db_session: Session, project: Project) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Nolan Burdock",
        mention_count=1,
    )
    db_session.add(entity)
    db_session.commit()
    return entity


def test_a_named_project_scopes_the_lookup_to_its_tenant(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    """An operator has no tenant, and row security hides every asset from a
    lookup made with none, so an app's avatar read 404ed as "Asset not found".
    The app names its project; the lookup runs under its tenant.
    """
    from backend.core.middleware.tenant_context import get_tenant_id
    from backend.modules.assets import registry

    entity = _person(db_session, project)
    seen: list[object] = []
    resolve = registry.resolve_asset_project

    def recording_resolve(session, kind, asset_id):
        seen.append(get_tenant_id())
        return resolve(session, kind, asset_id)

    with patch.object(registry, "resolve_asset_project", recording_resolve):
        response = admin_client.get(
            f"/api/assets/entity/{entity.id}/avatar", params={"project_id": str(project.id)}
        )

    assert response.status_code == 404
    assert response.json()["detail"] == "No avatar for this asset."
    assert seen == [project.tenant_id]


def test_an_asset_outside_the_named_project_is_not_found(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    entity = _person(db_session, project)
    other = Project(tenant_id=project.tenant_id, name="Other", owner_id=project.owner_id)
    db_session.add(other)
    db_session.commit()

    response = admin_client.get(
        f"/api/assets/entity/{entity.id}/avatar", params={"project_id": str(other.id)}
    )

    assert response.status_code == 404
    assert response.json()["detail"] == "Asset not found."
