"""Redeem a playback capability: stream one audio or video file by byte range."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response

from backend.api.files.access import readable_file_or_404
from backend.api.files.common import BlobByteStream, blob_stream_response, stream_blob
from backend.api.public_apps.file_admission import admit_public_file
from backend.core.db.session import get_session
from backend.core.middleware.resource_metering import admit_request
from backend.core.middleware.tenant_context import set_request_tenant_id
from backend.modules.object_storage.factory import object_signing_secret
from backend.modules.object_storage.media_tokens import (
    VIEWER_PREFIX,
    ViewerMediaGrant,
    playable_media_type,
    verify_media_token,
    verify_viewer_media_token,
)
from backend.modules.object_storage.read_bindings import BlobViewerUnavailable, viewer_binding_scope
from backend.modules.object_storage.signing import InvalidTokenError
from backend.modules.public_apps.media_scope import current_public_app_request

router = APIRouter(prefix="/media", tags=["media"])

_HEADERS = {
    "Cache-Control": "private, no-store",
    # The players that redeem these URLs run in sandboxed frames with
    # opaque origins, which a same-origin policy would refuse.
    "Cross-Origin-Resource-Policy": "cross-origin",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
}


def _invalid() -> HTTPException:
    return HTTPException(status_code=403, detail="invalid token")


@router.get("/{token}", response_class=Response)
async def stream_media(token: str, request: Request) -> Response:
    """Serve the granted file to a media element; the token is the credential.

    Every failure to redeem is the same 403, so a holder learns nothing about
    whether the object exists or which check refused it.
    """
    secret = object_signing_secret()
    if not secret:
        raise HTTPException(status_code=503, detail="Media playback is not configured")
    if token.startswith(VIEWER_PREFIX):
        return await _stream_viewer_media(token, request, secret)
    try:
        grant = verify_media_token(token, secret=secret)
    except InvalidTokenError as exc:
        raise _invalid() from exc
    set_request_tenant_id(request, grant.tenant_id)
    await admit_request(request)
    try:
        stream = stream_blob(
            grant.key,
            tenant_id=grant.tenant_id,
            project_id=grant.project_id,
            range_header=request.headers.get("range"),
        )
    except HTTPException as exc:
        # A granted object that no longer exists is an invalid grant; a range
        # error or a storage outage keeps its own status.
        if exc.status_code == 404:
            raise _invalid() from exc
        raise
    return blob_stream_response(stream, media_type=grant.content_type, headers=_HEADERS)


async def _stream_viewer_media(token: str, request: Request, secret: str) -> Response:
    try:
        grant = verify_viewer_media_token(token, secret=secret)
    except InvalidTokenError as exc:
        raise _invalid() from exc
    set_request_tenant_id(request, grant.tenant_id)
    await admit_request(request)
    range_header = request.headers.get("range")
    try:
        content_type, stream = await asyncio.to_thread(_admitted_stream, grant, range_header)
    except BlobViewerUnavailable as exc:
        raise _invalid() from exc
    except HTTPException as exc:
        # Missing, hidden and replaced files are all an invalid grant; a range
        # error or a storage outage keeps its status.
        if exc.status_code in (403, 404):
            raise _invalid() from exc
        raise
    return blob_stream_response(stream, media_type=content_type, headers=_HEADERS)


def _admitted_stream(
    grant: ViewerMediaGrant, range_header: str | None
) -> tuple[str, BlobByteStream]:
    """Restore the issuing viewer and repeat the read admission.

    Playback is viewing, so it needs read access only; downloading the file
    goes through the content route, which requires export.
    """
    with viewer_binding_scope(grant.binding) as user, get_session() as session:
        file_asset = readable_file_or_404(session, grant.project_id, grant.file_id, user)
        # A URL a published app minted is held to the app's file admission on
        # every range, so a viewer who loses access stops at the next one.
        app = current_public_app_request()
        if app is not None:
            admit_public_file(session, app, grant.project_id, file_asset)
        if file_asset.blob_key != grant.key or file_asset.tenant_id != grant.tenant_id:
            raise _invalid()
        content_type = playable_media_type(file_asset.content_type, file_asset.filename)
        if content_type is None:
            raise _invalid()
        stream = stream_blob(
            file_asset.blob_key,
            tenant_id=file_asset.tenant_id,
            project_id=grant.project_id,
            range_header=range_header,
        )
    return content_type, stream
