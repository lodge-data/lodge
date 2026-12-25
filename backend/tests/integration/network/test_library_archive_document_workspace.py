"""Office archives preserve original packages and account for every attached file."""

import io
import uuid
import zipfile

import pytest
from fastapi import HTTPException
from sqlmodel import Session

from backend.core.auth.base import AuthUser
from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.documents.workspace_attachments import DocumentWorkspaceAttachment
from backend.models.documents.workspaces import DocumentWorkspace
from backend.modules.library import operations
from backend.modules.library.transfers import archive_content, archive_io
from backend.modules.library.transfers.archive_content import export_entry
from backend.modules.library.transfers.archive_io import ArchiveWriter
from backend.modules.library.transfers.control import PlannedEntry
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.tests.support.data_access import access_fixture as access_fixture


@pytest.mark.parametrize("missing", [False, True])
def test_archive_document_original_bytes_and_referenced_attachment_completeness(
    monkeypatch, tmp_path, engine, owner_engine, access_fixture, missing
):
    f = access_fixture
    storage = LocalFilesystemBackend(tmp_path)
    monkeypatch.setattr(archive_content, "get_object_storage", lambda: storage)
    monkeypatch.setattr(archive_io, "get_object_storage", lambda: storage)
    source_id, attachment_id = uuid.uuid4(), uuid.uuid4()
    linked_id = uuid.uuid4() if missing else attachment_id
    url = f"/api/document-workspaces/{source_id}/attachments/{linked_id}/content"
    xml = ("<document>" + "Original document 文" * 20000 + url + "</document>").encode()
    attachment = bytes(range(256)) * 1000
    package = io.BytesIO()
    with zipfile.ZipFile(package, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("word/document.xml", xml)
        archive.writestr("word/media/embedded.bin", attachment)
    original = package.getvalue()
    storage.put("original.docx", original)
    storage.put("attached.bin", attachment)
    with tenant_scope(f.tenant), Session(owner_engine) as owner:
        operations.project_root(owner, f.project)
        owner.add(
            DocumentWorkspace(
                id=source_id,
                project_id=f.project,
                tenant_id=f.tenant,
                name="Office original",
                content_format="docx",
                blob_key="original.docx",
                blob_etag=str(uuid.uuid4()),
                format="docx",
                size_bytes=len(original),
                materialized_text="Full text",
            )
        )
        owner.flush()
        owner.add(
            DocumentWorkspaceAttachment(
                id=attachment_id,
                project_id=f.project,
                tenant_id=f.tenant,
                workspace_id=source_id,
                blob_key="attached.bin",
                filename="Attached.bin",
                content_type="application/octet-stream",
                size_bytes=len(attachment),
            )
        )
        owner.commit()
    user = AuthUser(
        user_id=f.principal.principal_id,
        email="reader@example.test",
        display_name="Reader",
        tenant_id=f.tenant,
    )
    entry = PlannedEntry(
        0, "document_workspace", source_id, None, None, "Office original", "Office original"
    )
    result = io.BytesIO()
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        with zipfile.ZipFile(result, "w") as archive:
            if missing:
                with pytest.raises(HTTPException) as denied:
                    export_entry(
                        session, f.project, user, entry, ArchiveWriter(archive, lambda: None)
                    )
                assert denied.value.status_code == 404
                return
            export_entry(session, f.project, user, entry, ArchiveWriter(archive, lambda: None))
    with zipfile.ZipFile(result) as archive:
        assert archive.read("Office original/document.docx") == original
        path = next(name for name in archive.namelist() if name.endswith("Attached.bin"))
        assert archive.read(path) == attachment
