from __future__ import annotations

from sqlmodel import Session

from backend.core.ingestion.source_blobs import persist_source_blob
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.documents.documents import Document
from backend.models.projects.projects import Project
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.object_storage.tenant_scoped import TenantScopedBackend


def test_source_blob_uses_document_project_tenant(
    db_session: Session,
    project: Project,
    tmp_path,
) -> None:
    document = Document(
        tenant_id=project.tenant_id,
        project_id=project.id,
        title="Tenant-scoped source",
        source_path="tenant-scoped.txt",
        mime_type="text/plain",
    )
    db_session.add(document)
    db_session.flush()
    backend = TenantScopedBackend(LocalFilesystemBackend(tmp_path))
    data = b"tenant-scoped source bytes"

    key = persist_source_blob(
        session=db_session,
        document_id=document.id,
        project_id=project.id,
        data=data,
        mime_type="text/plain",
        object_storage=backend,
    )

    assert document.original_blob_key == key
    with tenant_scope(project.tenant_id):
        assert backend.get(key) == data
