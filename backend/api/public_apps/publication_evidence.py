"""Release documents of a published app to its viewers as evidence (the publisher's side).

Hosted publications and external app registrations share this. A publisher
names the documents in the request that publishes the app, later with
``PUT /app-workspaces/{id}/publication/evidence-documents``, or in an external
app's registration and update (``evidence_document_ids``). Each one must be a
document the publisher reads (``asset.read.content``) in the app's project or a
source project the app reads now. The release holds only while that stays true;
``backend.modules.public_apps.evidence_documents`` decides it on every read.
"""

from __future__ import annotations

import uuid
from typing import Optional

from fastapi import HTTPException, Request
from pydantic import BaseModel, Field
from sqlmodel import Session

from backend.api.public_apps.publication_sources import record_app_change
from backend.core.auth.base import AuthUser
from backend.core.auth.viewer_principal import anonymous_reader_principal
from backend.modules.document_citations.access import (
    may_read_document_content,
    readable_quote_documents,
)
from backend.modules.public_apps.evidence_documents import (
    MAX_EVIDENCE_DOCUMENTS,
    EvidenceDocumentRefused,
    app_evidence_documents,
    declare_evidence_documents,
    released_evidence_documents,
)
from backend.modules.public_apps.sources import SourceOwner, live_source_projects


class PublicAppEvidenceDocumentRead(BaseModel):
    """One document the app releases, and whether its viewers read it now."""

    document_id: uuid.UUID
    #: The document's title, only when the caller can read its content.
    title: Optional[str]
    #: Whether the app's viewers read the document right now: the publisher who
    #: released it still reads it, and it is still in a project the app reads.
    released: bool


class PublicAppEvidenceDocumentsUpdate(BaseModel):
    """The complete list of evidence documents. A document left out is withdrawn."""

    model_config = {"extra": "forbid"}

    evidence_document_ids: list[uuid.UUID] = Field(max_length=MAX_EVIDENCE_DOCUMENTS)


def _app_projects(session: Session, owner: SourceOwner) -> list[uuid.UUID]:
    return [
        owner.project_id,
        *live_source_projects(
            session, app_id=owner.id, project_id=owner.project_id, tenant_id=owner.tenant_id
        ),
    ]


def evidence_reads(
    session: Session, owner: SourceOwner, user: AuthUser
) -> list[PublicAppEvidenceDocumentRead]:
    """The app's evidence documents as ``user`` manages them: a title only for a
    document ``user`` may read, and whether the app's viewers read it now."""

    ids = [row.document_id for row in app_evidence_documents(session, owner)]
    projects = _app_projects(session, owner)
    viewer = anonymous_reader_principal(
        publication_id=owner.id,
        project_id=projects[0],
        tenant_id=owner.tenant_id,
        display_name="evidence check",
        source_project_ids=projects[1:],
    )
    released = released_evidence_documents(session, viewer, ids)
    readable = readable_quote_documents(session, ids, tenant_id=owner.tenant_id, principal=user)
    return [
        PublicAppEvidenceDocumentRead(
            document_id=document_id,
            title=readable[document_id].title if document_id in readable else None,
            released=document_id in released,
        )
        for document_id in ids
    ]


def apply_evidence_documents(
    session: Session,
    request: Request,
    *,
    user: AuthUser,
    actor_id: uuid.UUID,
    owner: SourceOwner,
    target_id: str,
    requested: list[uuid.UUID],
) -> None:
    """Make the app's evidence documents ``requested``; the caller must read every one.

    Raises 422 for a document that is not a readable, releasable document of a
    project the app reads. The caller commits.
    """
    try:
        added, removed = declare_evidence_documents(
            session,
            owner=owner,
            requested=requested,
            actor_id=actor_id,
            app_projects=_app_projects(session, owner),
            can_read_content=lambda project_id: may_read_document_content(
                session, project_id, owner.tenant_id, user
            ),
        )
    except EvidenceDocumentRefused as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if not added and not removed:
        return
    record_app_change(
        session,
        request,
        user=user,
        owner=owner,
        target_id=target_id,
        event_type="public_app.evidence_documents_changed",
        details={
            "released": sorted(str(row.document_id) for row in added),
            "withdrawn": sorted(str(row.document_id) for row in removed),
        },
    )


__all__ = [
    "PublicAppEvidenceDocumentRead",
    "PublicAppEvidenceDocumentsUpdate",
    "apply_evidence_documents",
    "evidence_reads",
]
