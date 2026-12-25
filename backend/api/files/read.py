"""Project file metadata and byte-download routes."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import Response

from backend.api.auth import get_current_user
from backend.api.deps import get_session, verify_project_capability
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_asset_reads import resolve_asset_metadata
from backend.models.file_asset import FileAsset, FileAssetRead
from backend.modules.assets import AssetKind
from backend.modules.permissions.data_access.export_admission import (
    attachment_headers,
    inline_headers,
    inline_viewable,
    require_export,
)

from .access import readable_file_or_404
from .common import (
    blob_stream_response,
    file_or_404,
    stream_blob,
)

router = APIRouter()


@router.get("/{file_id}", response_model=FileAssetRead)
def get_file_asset(
    project_id: uuid.UUID,
    file_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> FileAssetRead:
    with get_session() as session:
        verify_project_capability(
            session,
            project_id,
            user,
            "asset.read.metadata",
            detail="File not found",
        )
        resolved = resolve_asset_metadata(session, FileAsset, "file", file_id)
        if resolved is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="File not found")
        file_asset = file_or_404(session, project_id, resolved[0].id)
        read = FileAssetRead.model_validate(file_asset)
        read.has_blob = bool(file_asset.blob_key)
        return read


@router.get(
    "/{file_id}/content",
    response_class=Response,
    responses={
        200: {
            "content": {
                "application/octet-stream": {"schema": {"type": "string", "format": "binary"}}
            },
            "description": "Complete original file bytes.",
        },
        206: {
            "content": {
                "application/octet-stream": {"schema": {"type": "string", "format": "binary"}}
            },
            "description": "Requested byte range.",
        },
    },
)
def download_file_asset(
    project_id: uuid.UUID,
    file_id: uuid.UUID,
    request: Request,
    download: bool = Query(
        default=False,
        description=(
            "Download the file instead of viewing it. Viewing a safe media type "
            "needs read access; downloading, or any type that cannot be shown "
            "inline, needs export access."
        ),
    ),
    user: AuthUser = Depends(get_current_user),
) -> Response:
    with get_session() as session:
        file_asset = readable_file_or_404(session, project_id, file_id, user)
        media_type = file_asset.content_type or "application/octet-stream"
        if not download and inline_viewable(media_type):
            headers = inline_headers(media_type, file_asset.filename)
        else:
            receipt = require_export(session, project_id, AssetKind.FILE, file_asset.id)
            headers = attachment_headers(receipt, file_asset.filename)
        stream = stream_blob(
            file_asset.blob_key,
            tenant_id=file_asset.tenant_id,
            project_id=project_id,
            range_header=request.headers.get("range"),
        )
        return blob_stream_response(stream, media_type=media_type, headers=headers)
