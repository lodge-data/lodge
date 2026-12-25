"""Generic project file upload route."""

from __future__ import annotations

import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    parse_actor,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.config import settings
from backend.core.auth.base import AuthUser
from backend.core.auth.file_creation import verify_file_creation
from backend.core.files import create_file_asset
from backend.models.file_asset import FileAssetRead
from backend.models.projects.projects import Project
from backend.modules.ontology.entity_evidence import DIRECT_UPLOAD_SOURCE
from backend.modules.operational_media import (
    MediaRole,
    MediaSourceClass,
    parse_operational_media_metadata,
)

from .common import size_label

router = APIRouter()

OPERATIONAL_MEDIA_CONTENT_TYPES = {
    "image/gif",
    "image/jpeg",
    "image/png",
    "image/webp",
    "video/mp4",
    "video/quicktime",
    "video/webm",
}


@router.post("/upload", response_model=FileAssetRead)
def upload_file_asset(
    project_id: uuid.UUID,
    file: UploadFile = File(...),
    media_caption: str | None = Form(default=None),
    media_captured_at: datetime | None = Form(default=None),
    media_source_label: str | None = Form(default=None),
    media_source_class: MediaSourceClass | None = Form(default=None),
    media_role: MediaRole | None = Form(default=None),
    media_collection_id: str | None = Form(default=None),
    media_latitude: float | None = Form(default=None),
    media_longitude: float | None = Form(default=None),
    media_footprint: str | None = Form(default=None),
    user: AuthUser = Depends(get_current_user),
) -> FileAssetRead:
    """Store arbitrary project attachment bytes as a generic File asset."""
    with get_session() as session:
        verify_file_creation(session, project_id, user)
        verify_project_irb_active(
            session,
            project_id,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        actor_id = parse_actor(user)
        project = session.get(Project, project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="Project not found")
        data = file.file.read()
        if not data:
            raise HTTPException(status_code=400, detail="Uploaded file is empty")
        if len(data) > settings.max_upload_bytes:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail=f"File too large (max {size_label(settings.max_upload_bytes)})",
            )
        filename = Path(file.filename or "attachment.bin").name or "attachment.bin"
        content_type = file.content_type or "application/octet-stream"
        media_metadata = parse_operational_media_metadata(
            caption=media_caption,
            captured_at=media_captured_at,
            source_label=media_source_label,
            source_class=media_source_class,
            role=media_role,
            collection_id=media_collection_id,
            latitude=media_latitude,
            longitude=media_longitude,
            footprint_json=media_footprint,
        )
        metadata: dict[str, Any] = {"source": DIRECT_UPLOAD_SOURCE}
        if media_metadata is not None:
            if content_type not in OPERATIONAL_MEDIA_CONTENT_TYPES:
                raise HTTPException(
                    status_code=422,
                    detail="Operational media must be PNG, JPEG, WebP, GIF, MP4, MOV, or WebM",
                )
            metadata["operational_media"] = media_metadata.storage_dict()
        file_asset = create_file_asset(
            session,
            project_id=project_id,
            tenant_id=project.tenant_id,
            created_by=actor_id,
            data=data,
            filename=filename,
            content_type=content_type,
            name=filename,
            metadata=metadata,
        )
        session.commit()
        session.refresh(file_asset)
        read = FileAssetRead.model_validate(file_asset)
        read.has_blob = bool(file_asset.blob_key)
        return read
