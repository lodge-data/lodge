"""Document editor creation and WOPI reads use the resource's storage owner."""

from __future__ import annotations

import io
import uuid
from pathlib import Path

import pytest
from docx import Document as DocxDocument
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.middleware.tenant_context import tenant_scope
from backend.core.wopi.seed import load_or_recover_docx_blob
from backend.models.documents.workspaces import DocumentWorkspace
from backend.models.projects.projects import Project
from backend.modules.object_storage.base import ObjectNotFoundError
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.object_storage.tenant_scoped import TenantScopedBackend, project_storage_scope
from backend.tests.api.apps.realtime_collab_helpers import _document


@pytest.mark.parametrize("tenantless", [False, True])
def test_open_source_seeds_and_reads_docx_in_resource_scope(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    tenantless: bool,
) -> None:
    if tenantless:
        project.tenant_id = None
        db_session.add(project)
        db_session.commit()
    source = _document(db_session, project)
    storage = TenantScopedBackend(LocalFilesystemBackend(tmp_path))
    monkeypatch.setattr("backend.core.wopi.blob_revisions.get_object_storage", lambda: storage)
    monkeypatch.setattr("backend.core.wopi.seed.get_object_storage", lambda: storage)

    response = admin_client.post(
        f"/api/projects/{project.id}/document-workspaces/open-source/{source.id}"
    )
    assert response.status_code == 200, response.text
    workspace = db_session.get(DocumentWorkspace, uuid.UUID(response.json()["id"]))
    assert workspace is not None
    assert workspace.tenant_id == project.tenant_id
    with tenant_scope(None):
        blob, recovered = load_or_recover_docx_blob(
            db_session, workspace, actor_id=project.owner_id
        )
    assert not recovered
    assert "First paragraph." in "\n".join(
        p.text for p in DocxDocument(io.BytesIO(blob)).paragraphs
    )
    prefix = f"tenantless-projects/{project.id}" if tenantless else f"tenants/{project.tenant_id}"
    assert (tmp_path / prefix / workspace.blob_key).read_bytes() == blob
    with project_storage_scope(None, uuid.uuid4()):
        with pytest.raises(ObjectNotFoundError):
            storage.get(workspace.blob_key)
    reopened = admin_client.post(
        f"/api/projects/{project.id}/document-workspaces/open-source/{source.id}"
    )
    assert reopened.status_code == 200, reopened.text
    assert reopened.json()["id"] == str(workspace.id)
