"""Mint a playback URL for one project audio or video file."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel

from backend.api.auth import get_current_user
from backend.api.deps import get_session
from backend.core.auth.base import AuthUser
from backend.modules.object_storage.factory import object_signing_secret
from backend.modules.object_storage.media_tokens import (
    MEDIA_TOKEN_TTL_SECONDS,
    ViewerMediaGrant,
    make_viewer_media_token,
    playable_media_type,
)
from backend.modules.object_storage.read_bindings import (
    BlobViewerUnavailable,
    binding_ttl,
    capture_viewer_binding,
)

from .access import readable_file_or_404

router = APIRouter()


class MediaUrlRead(BaseModel):
    url: str
    content_type: str
    expires_at: datetime


@router.post("/{file_id}/media-url", response_model=MediaUrlRead)
def create_media_url(
    project_id: uuid.UUID,
    file_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> MediaUrlRead:
    """A short-lived URL a media element can stream and seek without a session.

    Playback is viewing, so the caller needs read access, not export. The URL
    is bound to this viewer: each redemption restores them and repeats the read
    check, so losing access refuses the next byte range.
    """
    secret = object_signing_secret()
    if not secret:
        raise HTTPException(status_code=503, detail="Media playback is not configured")
    with get_session() as session:
        file_asset = readable_file_or_404(session, project_id, file_id, user)
        content_type = playable_media_type(file_asset.content_type, file_asset.filename)
        if content_type is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Only audio and video files can be played",
            )
        try:
            binding = capture_viewer_binding(user)
        except BlobViewerUnavailable as exc:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Media playback is unavailable for this viewer",
            ) from exc
        grant = ViewerMediaGrant(
            file_id=file_asset.id,
            key=file_asset.blob_key,
            tenant_id=file_asset.tenant_id,
            project_id=project_id,
            binding=binding,
        )
    try:
        lifetime = binding_ttl(binding, MEDIA_TOKEN_TTL_SECONDS)
    except BlobViewerUnavailable as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Viewer credential expired"
        ) from exc
    token = make_viewer_media_token(grant, secret=secret, expires_in_seconds=lifetime)
    return MediaUrlRead(
        url=f"/api/media/{token}",
        content_type=content_type,
        expires_at=datetime.now(UTC) + timedelta(seconds=lifetime),
    )
