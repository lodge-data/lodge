"""Tenant-scoped generic file routes for system administrators."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.config import settings
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.users import User
from backend.models.file_asset import FileAsset
from backend.models.projects.projects import Project
from backend.modules.object_storage import get_object_storage

pytestmark = pytest.mark.integration


def test_tenantless_system_admin_can_upload_and_download_tenant_scoped_file(
    admin_client: TestClient,
    admin_user: User,
    db_session: Session,
    project: Project,
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert admin_user.tenant_id is None
    monkeypatch.setattr(settings, "object_storage_tenant_scoped", True)
    monkeypatch.setattr(settings, "object_storage_local_root", str(tmp_path))
    monkeypatch.setattr(
        "backend.modules.tenants.settings.get_effective_tenant_quota",
        lambda *_args, **_kwargs: None,
    )
    data = b"tenant-scoped chat attachment"

    upload = admin_client.post(
        f"/api/projects/{project.id}/files/upload",
        files={"file": ("evidence.png", data, "image/png")},
    )

    assert upload.status_code == 200, upload.text
    file_id = uuid.UUID(upload.json()["id"])
    content = admin_client.get(f"/api/projects/{project.id}/files/{file_id}/content")
    assert content.status_code == 200, content.text
    assert content.content == data

    db_session.expire_all()
    file_asset = db_session.get(FileAsset, file_id)
    assert file_asset is not None
    assert file_asset.tenant_id == project.tenant_id
    with tenant_scope(project.tenant_id):
        assert get_object_storage().get(file_asset.blob_key) == data
