"""A video file's scrub storyboard: its manifest and its JPEG sprite sheets."""

from __future__ import annotations

import hashlib
import json
import logging
import uuid

from fastapi import APIRouter, Depends, Header, HTTPException, status
from fastapi.responses import JSONResponse, Response

from backend.api.auth import get_current_user
from backend.api.deps import get_session
from backend.core.auth.base import AuthUser
from backend.modules.metering.admission import AdmissionRefused
from backend.modules.object_storage import (
    ObjectNotFoundError,
    ObjectStorageError,
    get_object_storage,
    project_storage_scope,
)
from backend.modules.object_storage.media_tokens import playable_media_type
from backend.modules.video_storyboards.layout import sheet_range
from backend.modules.video_storyboards.store import current_storyboard, request_storyboard

from .access import readable_file_or_404

logger = logging.getLogger(__name__)
router = APIRouter()

_NO_STORE = "private, no-store"
# A file keeps its id when a connector sync or an agent revision replaces its
# bytes, and the storyboard is then regenerated at the same URLs. Ready
# responses are therefore revalidated on every use: an unchanged storyboard
# costs a 304 with no body and no storage read, a replaced one is never served
# stale.
_REVALIDATE = "private, no-cache"


@router.get("/{file_id}/storyboard")
def read_storyboard(
    project_id: uuid.UUID,
    file_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
    if_none_match: str | None = Header(default=None),
) -> Response:
    """The storyboard manifest, queuing its generation on the first request.

    ``pending`` while it is generated, ``ready`` with tile times and sheet
    geometry, ``unavailable`` for a file that is not a video or whose
    storyboard could not be generated.
    """
    from backend.workers.video_storyboards import generate_video_storyboard

    with get_session() as session:
        file_asset = readable_file_or_404(session, project_id, file_id, user)
        media_type = playable_media_type(file_asset.content_type, file_asset.filename)
        if media_type is None or not media_type.startswith("video/"):
            return _manifest_response({"status": "unavailable"})
        payload, queued = request_storyboard(session, file_asset)
        session.commit()
    if queued is not None:
        storyboard_id, token = queued
        try:
            generate_video_storyboard.send(str(storyboard_id), str(token))
        except Exception:
            # The committed pending row is the recovery source: the first
            # request after it goes stale queues the generation again.
            logger.exception("Storyboard %s could not be queued", storyboard_id)
    if payload["status"] != "ready":
        return _manifest_response(payload)
    body = json.dumps(payload, separators=(",", ":")).encode()
    etag = _etag(body)
    if if_none_match == etag:
        return _not_modified(etag)
    return Response(
        body,
        media_type="application/json",
        headers={"Cache-Control": _REVALIDATE, "ETag": etag},
    )


@router.get("/{file_id}/storyboard/{sheet}")
def read_storyboard_sheet(
    project_id: uuid.UUID,
    file_id: uuid.UUID,
    sheet: int,
    user: AuthUser = Depends(get_current_user),
    if_none_match: str | None = Header(default=None),
) -> Response:
    """One JPEG sheet; ``sheet_count`` is the whole-video overview sheet."""
    with get_session() as session:
        file_asset = readable_file_or_404(session, project_id, file_id, user)
        storyboard = current_storyboard(session, file_asset)
        if storyboard is None or storyboard.status != "ready" or storyboard.blob_key is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Storyboard not ready")
        span = sheet_range(storyboard.manifest or {}, sheet)
        if span is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Storyboard sheet not found")
        tenant_id, blob_key = file_asset.tenant_id, storyboard.blob_key
    etag = _etag(f"{blob_key}#{sheet}".encode())
    if if_none_match == etag:
        return _not_modified(etag)
    offset, length = span
    with project_storage_scope(tenant_id, project_id):
        try:
            data = get_object_storage().range_reader(blob_key).read(offset, length)
        except ObjectNotFoundError as exc:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Storyboard sheet not found") from exc
        except AdmissionRefused as exc:
            raise HTTPException(
                status.HTTP_429_TOO_MANY_REQUESTS, "Storage operation allowance exhausted"
            ) from exc
        except ObjectStorageError as exc:
            raise HTTPException(
                status.HTTP_503_SERVICE_UNAVAILABLE, "File storage unavailable"
            ) from exc
    return Response(
        data, media_type="image/jpeg", headers={"Cache-Control": _REVALIDATE, "ETag": etag}
    )


def _not_modified(etag: str) -> Response:
    return Response(
        status_code=status.HTTP_304_NOT_MODIFIED,
        headers={"Cache-Control": _REVALIDATE, "ETag": etag},
    )


def _manifest_response(payload: dict) -> JSONResponse:
    return JSONResponse(payload, headers={"Cache-Control": _NO_STORE})


def _etag(identity: bytes) -> str:
    """A strong validator: the manifest's own bytes, or the packed blob and sheet served.

    Same form as ``public_apps.caching.body_etag``; importing that module here
    would close an import cycle through the network routes.
    """
    return '"' + hashlib.sha256(identity).hexdigest()[:32] + '"'
