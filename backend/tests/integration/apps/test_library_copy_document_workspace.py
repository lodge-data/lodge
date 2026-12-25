"""Copied office documents keep full package bytes and independent attachment links."""

from __future__ import annotations

import io
import uuid
import zipfile

import pytest
from fastapi import HTTPException
from sqlmodel import Session, select

from backend.core.auth.base import AuthUser
from backend.core.middleware.library_context import library_folder_scope
from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.documents.workspace_attachments import DocumentWorkspaceAttachment
from backend.models.documents.workspaces import DocumentWorkspace
from backend.modules.library import operations
from backend.modules.library.transfers import blob_stream, document_package
from backend.modules.library.transfers.copy_document_workspace import clone_document_workspace
from backend.modules.object_storage import transaction_writes
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.tests.support.data_access import access_fixture as access_fixture


@pytest.mark.parametrize("missing_attachment", [False, True])
def test_document_workspace_copy_rewrites_full_packages_and_refuses_unavailable_attachments(
    monkeypatch,
    tmp_path,
    engine,
    owner_engine,
    access_fixture,
    missing_attachment,
):
    f = access_fixture
    user = AuthUser(
        user_id=f.principal.principal_id,
        email="reader@example.test",
        display_name="Reader",
        tenant_id=f.tenant,
    )
    storage = LocalFilesystemBackend(tmp_path)
    for module in (blob_stream, document_package, transaction_writes):
        monkeypatch.setattr(module, "get_object_storage", lambda: storage)
    source_id, attachment_id = uuid.uuid4(), uuid.uuid4()
    linked_id = uuid.uuid4() if missing_attachment else attachment_id
    url = f"/api/document-workspaces/{source_id}/attachments/{linked_id}/content"
    # Force an attachment URL across the package transform's read boundary.
    text = "Complete content " * 30000
    text += "X" * ((256 * 1024 - 40 - len(text)) % (256 * 1024))
    xml = ("<document>" + text + url + "</document>").encode()
    binary = bytes(range(256)) * 1000
    package = io.BytesIO()
    with zipfile.ZipFile(package, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.comment = b"Preserved package comment"
        archive.writestr("word/document.xml", xml)
        archive.writestr("word/_rels/document.xml.rels", f'<Relationship Target="{url}"/>')
        archive.writestr("word/media/complete.bin", binary)
    storage.put("source/document.docx", package.getvalue())
    storage.put("source/attachment.bin", binary)
    source_etag = str(uuid.uuid4())
    with tenant_scope(f.tenant), Session(owner_engine) as owner:
        root = operations.project_root(owner, f.project)
        source = DocumentWorkspace(
            id=source_id,
            project_id=f.project,
            tenant_id=f.tenant,
            name="Source document",
            content_format="docx",
            blob_key="source/document.docx",
            blob_etag=source_etag,
            format="docx",
            size_bytes=len(package.getvalue()),
            materialized_text=text + url,
            legacy_blocknote_json={"full": [text, {"attachment": url}]},
            settings_json={"attachment": url},
        )
        owner.add(source)
        owner.flush()
        owner.add(
            DocumentWorkspaceAttachment(
                id=attachment_id,
                project_id=f.project,
                tenant_id=f.tenant,
                workspace_id=source.id,
                blob_key="source/attachment.bin",
                filename="Complete attachment.bin",
                content_type="application/octet-stream",
                size_bytes=len(binary),
            )
        )
        owner.commit()
    with tenant_scope(f.tenant), principal_scope(f.principal), library_folder_scope(root):
        if missing_attachment:
            with Session(engine) as session, pytest.raises(HTTPException) as denied:
                clone_document_workspace(
                    session, f.project, source_id, user, uuid.uuid4(), lambda: None
                )
            assert denied.value.status_code == 404
            assert set(storage.list()) == {"source/document.docx", "source/attachment.bin"}
            return
        with Session(engine) as session:
            target, _ = clone_document_workspace(
                session, f.project, source_id, user, uuid.uuid4(), lambda: None
            )
            copied = session.exec(
                select(DocumentWorkspaceAttachment).where(
                    DocumentWorkspaceAttachment.workspace_id == target.id,
                )
            ).one()
            new_url = f"/api/document-workspaces/{target.id}/attachments/{copied.id}/content"
            assert copied.id != attachment_id and copied.blob_key != "source/attachment.bin"
            assert storage.get(copied.blob_key) == binary
            assert target.materialized_text == text + new_url
            assert target.legacy_blocknote_json == {"full": [text, {"attachment": new_url}]}
            assert target.settings_json == {"attachment": new_url}
            assert target.blob_key != "source/document.docx" and target.blob_etag != source_etag
            with zipfile.ZipFile(io.BytesIO(storage.get(target.blob_key))) as archive:
                assert archive.read("word/document.xml") == xml.replace(
                    url.encode(), new_url.encode()
                )
                assert archive.read("word/media/complete.bin") == binary
                assert new_url.encode() in archive.read("word/_rels/document.xml.rels")
                assert archive.comment == b"Preserved package comment"
            target_key, attachment_key = target.blob_key, copied.blob_key
            session.rollback()
            assert not storage.exists(target_key) and not storage.exists(attachment_key)
            assert storage.get("source/attachment.bin") == binary
