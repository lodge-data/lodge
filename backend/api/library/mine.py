"""My files and Shared with me: the per-person views of a project Library."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query

from backend.api.auth import get_current_user
from backend.api.deps import get_session, verify_project_capability
from backend.api.library.browse import ItemList, _folder_out, _view_request
from backend.api.library.common import read_context
from backend.core.auth.base import AuthUser
from backend.models.assets.folders import AssetFolder
from backend.modules.library import my_files
from backend.modules.library import operations as library
from backend.modules.library.items import annotate_assets
from backend.modules.library.operations import LibraryError
from backend.modules.library.schemas import FolderOut

router = APIRouter(prefix="/projects/{project_id}/library", tags=["library"])


@router.get("/my-files", response_model=FolderOut)
def get_my_files(project_id: uuid.UUID, user: AuthUser = Depends(get_current_user)) -> FolderOut:
    """The caller's own folder in this project, created the first time it is opened."""
    with get_session() as session:
        ctx = read_context(session, project_id, user)
        if ctx.user_id is None:
            raise HTTPException(status_code=403, detail="Only people have My files")
        try:
            folder_id = library.personal_folder(session, project_id, actor=user)
        except LibraryError as error:
            raise HTTPException(status_code=error.status_code, detail=str(error)) from error
        session.commit()
        folder = session.get(AssetFolder, folder_id)
        if folder is None:
            raise HTTPException(status_code=404, detail="Folder not found")
        return _folder_out(session, ctx, folder)


@router.get("/my-app-versions", response_model=list[my_files.AppTestVersion])
def list_my_app_versions(
    project_id: uuid.UUID, user: AuthUser = Depends(get_current_user)
) -> list[my_files.AppTestVersion]:
    """The caller's own unmerged test versions of the project's apps, newest first."""
    with get_session() as session:
        ctx = read_context(session, project_id, user)
        verify_project_capability(session, project_id, user, "app.read")
        verify_project_capability(session, project_id, user, "branch.read")
        if ctx.user_id is None:
            return []
        return my_files.my_app_versions(session, project_id, ctx.user_id)


@router.get("/shared", response_model=ItemList)
def list_shared_with_me(
    project_id: uuid.UUID,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    user: AuthUser = Depends(get_current_user),
) -> ItemList:
    """Items other people shared with the caller or their groups, wherever they live."""
    with get_session() as session:
        ctx = read_context(session, project_id, user)
        if ctx.user_id is None:
            return ItemList(items=[], offset=offset, limit=limit, has_more=False)
        items, more = my_files.list_shared_with_me(session, _view_request(ctx, limit, offset))
        annotate_assets(session, project_id, items)
        return ItemList(items=items, offset=offset, limit=limit, has_more=more)
