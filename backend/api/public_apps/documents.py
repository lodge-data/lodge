"""The evidence documents and governed project files a published app may read.

A visitor reads a document's page text only when the app releases that document
as evidence (``backend.modules.public_apps.evidence_documents``). The signed-in
handler serves the read and decides the release itself, so a document the app
does not release is "Not found" there. The guard here adds what a public read
needs on top: the document must be releasable to a published app (its
``embed`` requirement), as every public read's records are.

The original document file is not served to visitors. Disclosing a whole
original takes payload evidence that the database grants only to accountable
principals (``lodge_private.transfer_principal_current``), never to an
anonymous reader.

Project file bytes (``GET /projects/{project_id}/files/{file_id}/content``) and
playback URLs for project audio and video
(``POST /projects/{project_id}/files/{file_id}/media-url``) are served under one
decision, ``backend.api.public_apps.file_admission.admit_public_file``, which
media redemption repeats for every byte range.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from uuid import UUID

from fastapi import APIRouter, HTTPException

from backend.api.deps import get_session
from backend.api.documents import pages as pages_api
from backend.api.files import media as file_media_api
from backend.api.files import read as file_read_api
from backend.api.files import router as files_router
from backend.api.files.common import file_or_404
from backend.api.public_apps.file_admission import admit_public_file
from backend.api.public_apps.reads import PUBLIC_APP_PREFIX, PublicRead, register_reads
from backend.api.public_apps.scope import PublicAppRequest
from backend.api.public_apps.type_limits import UNCONFINED
from backend.models.documents.documents import Document
from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.record_admission import hidden_ids

router = APIRouter(prefix=PUBLIC_APP_PREFIX, tags=["public-apps"])

_NOT_FOUND = "Document not found"


def released_document(app: PublicAppRequest, call: Mapping[str, Any], project: UUID) -> None:
    """Admit only a document the app may disclose to its visitors (``embed``)."""

    # The route validated the path parameter as a UUID before the guard runs.
    document_id = UUID(str(call["document_id"]))
    with get_session() as session:
        document = session.get(Document, document_id)
        if (
            document is None
            or document.project_id is None
            or hidden_ids(session, document.project_id, AssetKind.DOCUMENT, [document_id])
        ):
            raise HTTPException(status_code=404, detail=_NOT_FOUND)


def public_file_content(app: PublicAppRequest, call: Mapping[str, Any], project: UUID) -> None:
    """Admit a project file's bytes, or a playback URL for them, without widening access."""

    file_id = UUID(str(call["file_id"]))
    with get_session() as session:
        admit_public_file(session, app, project, file_or_404(session, project, file_id))


def public_file_playback(app: PublicAppRequest, call: Mapping[str, Any], project: UUID) -> None:
    """Admit a playback URL like the file's bytes, and never while viewing as someone.

    A URL is bound to a live viewer session it can be redeemed under. Viewing
    as someone has none, so such a URL could never play: refuse it plainly.
    """

    if app.viewing is not None:
        raise HTTPException(
            status_code=403, detail="Media playback is unavailable while viewing as someone"
        )
    public_file_content(app, call, project)


PUBLIC_DOCUMENT_READS: tuple[PublicRead, ...] = (
    PublicRead(
        "/documents/{document_id}/pages/{page_number}",
        pages_api.router,
        pages_api.get_document_page,
        "public_app_document_page",
        types=UNCONFINED,
        guard=released_document,
    ),
    PublicRead(
        "/projects/{project_id}/files/{file_id}/content",
        files_router,
        file_read_api.download_file_asset,
        "public_app_file_content",
        types=UNCONFINED,
        fixed={"download": False},
        guard=public_file_content,
    ),
    # A playback URL streams by byte range, so a video never travels whole
    # through the app bridge. Redeeming it repeats ``admit_public_file``.
    PublicRead(
        "/projects/{project_id}/files/{file_id}/media-url",
        files_router,
        file_media_api.create_media_url,
        "public_app_file_media_url",
        types=UNCONFINED,
        method="POST",
        guard=public_file_playback,
    ),
)

register_reads(router, PUBLIC_DOCUMENT_READS)

__all__ = ["PUBLIC_DOCUMENT_READS", "router"]
