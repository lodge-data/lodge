"""Google Drive connector utility routes."""

from __future__ import annotations

import logging
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import Field

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    get_visible_or_404,
    verify_project_access,
    verify_project_export_controls,
)
from backend.api.response_docs import OpenResponse
from backend.core.auth.base import AuthUser
from backend.core.connectors.security.resource_ids import FOLDER_ID_RE as _FOLDER_ID_RE
from backend.models.connectors.configs import ConnectorConfig

router = APIRouter()
logger = logging.getLogger(__name__)


class DriveItem(OpenResponse):
    id: str
    name: str = Field(description="Falls back to the id when Drive returns no name.")


class DriveFolderPage(OpenResponse):
    folders: list[DriveItem]
    next_page_token: str | None = Field(description="null on the last page.")


class SharedDrivePage(OpenResponse):
    drives: list[DriveItem]
    next_page_token: str | None = Field(description="null on the last page.")


def _load_drive_provider_for(connector_id: uuid.UUID, user: AuthUser):
    """Verify access and build a fresh GoogleDriveStorageProvider."""
    from backend.core.connectors.providers.google_drive import GoogleDriveStorageProvider
    from backend.core.connectors.security.accounts import (
        load_connector_credentials,
        require_connection_owner,
    )

    with get_session() as session:
        connector = get_visible_or_404(
            session, ConnectorConfig, connector_id, detail="Connector not found"
        )
        verify_project_access(session, connector.project_id, user, capability="connector.read")
        verify_project_export_controls(
            session,
            connector.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )
        if connector.connector_type != "google_drive":
            raise HTTPException(
                status_code=400,
                detail="Drive operations only supported for Google Drive connectors",
            )
        # Account owners browse the provider to select resources. Other users may
        # use only the saved binding, not enumerate the whole connected drive.
        require_connection_owner(session, connector, user.user_id)
        credentials = load_connector_credentials(session, connector, actor_id=user.user_id)

    return GoogleDriveStorageProvider(credentials=credentials)


def _wrap_drive_call(connector_id: uuid.UUID, exc: Exception, op: str) -> HTTPException:
    from backend.core.connectors.sources.google_drive import GoogleDriveSource

    error = GoogleDriveSource.categorize_error(exc)
    logger.warning(
        "%s failed for connector %s: %s (%s)",
        op,
        connector_id,
        type(exc).__name__,
        error.kind,
    )
    return HTTPException(status_code=502, detail=f"{op} failed ({error.kind})")


@router.get("/{connector_id}/drive/folders", response_model=DriveFolderPage)
async def list_drive_folders(
    connector_id: uuid.UUID,
    parent: str = Query("root"),
    page_token: str | None = Query(None),
    drive_id: str | None = Query(None),
    user: AuthUser = Depends(get_current_user),
) -> dict:
    """List immediate subfolders for the folder picker modal."""
    if parent != "root" and not _FOLDER_ID_RE.match(parent):
        raise HTTPException(status_code=400, detail="Invalid parent folder ID")
    if drive_id is not None and not _FOLDER_ID_RE.match(drive_id):
        raise HTTPException(status_code=400, detail="Invalid drive ID")

    provider = _load_drive_provider_for(connector_id, user)
    try:
        return await provider.list_folders(parent=parent, page_token=page_token, drive_id=drive_id)
    except Exception as exc:
        raise _wrap_drive_call(connector_id, exc, "Folder listing") from exc


@router.get("/{connector_id}/drive/shared-drives", response_model=SharedDrivePage)
async def list_drive_shared_drives(
    connector_id: uuid.UUID,
    page_token: str | None = Query(None),
    user: AuthUser = Depends(get_current_user),
) -> dict:
    """Enumerate shared drives the connector's credentials can access."""
    provider = _load_drive_provider_for(connector_id, user)
    try:
        return await provider.list_shared_drives(page_token=page_token)
    except Exception as exc:
        raise _wrap_drive_call(connector_id, exc, "Shared drive listing") from exc
