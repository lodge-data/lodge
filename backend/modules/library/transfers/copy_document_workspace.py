"""Copy editable documents and attachment bytes to independent workspace identities."""

from __future__ import annotations

import uuid
from collections.abc import Callable

from fastapi import HTTPException
from sqlmodel import Session, select

from backend.core.auth.base import AuthUser
from backend.models.documents.workspace_attachments import DocumentWorkspaceAttachment
from backend.models.documents.workspaces import DocumentWorkspace
from backend.modules.assets import AssetKind
from backend.modules.library.operations import ItemRef
from backend.modules.library.transfers.admission import evidence, source_or_404
from backend.modules.library.transfers.blob_stream import copy_blob
from backend.modules.library.transfers.copy_configuration import (
    copy_input_scope,
    copy_name,
    record_copy,
)
from backend.modules.library.transfers.document_package import (
    AttachmentLinks,
    copy_document_package,
)


def clone_document_workspace(
    session: Session,
    project_id: uuid.UUID,
    source_id: uuid.UUID,
    user: AuthUser,
    job_id: uuid.UUID,
    checkpoint: Callable[[], None],
) -> tuple[DocumentWorkspace, frozenset[uuid.UUID]]:
    source_or_404(session, project_id, user, ItemRef("document_workspace", source_id), copy=True)
    source = session.exec(
        select(DocumentWorkspace)
        .where(
            DocumentWorkspace.id == source_id,
        )
        .with_for_update(read=True)
    ).one()
    captured = evidence(session, project_id, ItemRef("document_workspace", source_id), export=False)
    target_id = uuid.uuid4()
    links = AttachmentLinks(source.id, target_id)
    actor = uuid.UUID(user.user_id) if user.principal_kind == "user" else None
    target = DocumentWorkspace(
        id=target_id,
        project_id=project_id,
        tenant_id=source.tenant_id,
        name=copy_name(AssetKind.DOCUMENT_WORKSPACE, source.name, target_id),
        description=source.description,
        content_format=source.content_format,
        source_document_id=source.source_document_id,
        source_document_version_id=source.source_document_version_id,
        materialized_text=links.json(source.materialized_text),
        legacy_blocknote_json=links.json(source.legacy_blocknote_json),
        settings_json=links.json(source.settings_json),
        created_by=actor,
    )
    if source.blob_key is not None:
        target.blob_etag = str(uuid.uuid4())
        target.format = source.format or "docx"
        target.blob_key = f"document-workspaces/{target_id}/v{target.blob_etag}.{target.format}"
        target.size_bytes = copy_document_package(
            session,
            source.blob_key,
            target.blob_key,
            "application/vnd.oasis.opendocument.text"
            if target.format == "odt"
            else "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            links,
            checkpoint,
        )
    with copy_input_scope(session, project_id, user, "document_workspace", target.id):
        session.add(target)
        session.flush()
        copied_attachments: set[uuid.UUID] = set()
        attachments = session.exec(
            select(DocumentWorkspaceAttachment)
            .where(
                DocumentWorkspaceAttachment.workspace_id == source.id,
            )
            .with_for_update(read=True)
            .execution_options(stream_results=True, yield_per=100)
        )
        try:
            for attachment in attachments:
                checkpoint()
                copied_attachments.add(attachment.id)
                identity = links.attachment_id(attachment.id)
                key = f"document-workspace-attachments/{target_id}/{identity}"
                size = copy_blob(
                    session, attachment.blob_key, key, attachment.content_type, checkpoint
                )
                session.add(
                    DocumentWorkspaceAttachment(
                        id=identity,
                        tenant_id=target.tenant_id,
                        project_id=project_id,
                        workspace_id=target_id,
                        blob_key=key,
                        filename=attachment.filename,
                        content_type=attachment.content_type,
                        size_bytes=size,
                        uploaded_by=actor,
                    )
                )
                session.flush()
        finally:
            attachments.close()
        if not links.referenced_ids <= copied_attachments:
            raise HTTPException(404, "An attached file is unavailable")
    captured |= evidence(
        session, project_id, ItemRef("document_workspace", source_id), export=False
    )
    record_copy(session, AssetKind.DOCUMENT_WORKSPACE, source, target, user, job_id)
    return target, captured
