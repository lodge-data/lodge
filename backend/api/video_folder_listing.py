"""Folder-scoped, access-controlled video listing."""

import uuid

from fastapi import HTTPException
from sqlalchemy.orm import aliased
from sqlmodel import Session, col

from backend.api.deps import parse_actor
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.models.assets.folders import AssetFolder, AssetFolderPlacement
from backend.models.file_asset import FileAsset
from backend.models.video import VideoAsset
from backend.modules.assets import AssetKind


def videos_in_folder(
    session: Session,
    stmt,
    project_id: uuid.UUID,
    folder_id: uuid.UUID,
    user: AuthUser,
    *,
    owned_only: bool,
):
    if current_project_branch_id() is not None:
        raise HTTPException(status_code=409, detail="Select Main to find saved videos")
    folder = session.get(AssetFolder, folder_id)
    if (
        folder is None
        or folder.project_id != project_id
        or folder.trashed_at is not None
        or folder.purged_at is not None
    ):
        raise HTTPException(status_code=404, detail="Folder not found")
    placement = aliased(AssetFolderPlacement)
    stmt = (
        stmt.join(FileAsset, col(FileAsset.id) == col(VideoAsset.source_file_id))
        .join(placement, col(placement.logical_asset_id) == col(VideoAsset.id))
        .where(
            FileAsset.project_id == project_id,
            col(FileAsset.archived_at).is_(None),
            col(FileAsset.deleted_at).is_(None),
            placement.project_id == project_id,
            placement.asset_kind == AssetKind.VIDEO.value,
            placement.folder_id == folder_id,
            col(placement.trashed_at).is_(None),
            col(placement.purged_at).is_(None),
        )
    )
    if owned_only:
        actor = parse_actor(user)
        file_placement = aliased(AssetFolderPlacement)
        stmt = stmt.join(
            file_placement, col(file_placement.logical_asset_id) == col(FileAsset.id)
        ).where(
            VideoAsset.created_by == actor,
            FileAsset.created_by == actor,
            file_placement.project_id == project_id,
            file_placement.asset_kind == AssetKind.FILE.value,
            file_placement.folder_id == folder_id,
            col(file_placement.trashed_at).is_(None),
            col(file_placement.purged_at).is_(None),
        )
    return stmt
