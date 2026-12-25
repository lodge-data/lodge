"""Sharing dialog data, the per-person access check, and folder requirements."""

from __future__ import annotations

import uuid
from dataclasses import asdict
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field

from backend.api.auth import get_current_user
from backend.api.auth.tenant_capabilities import has_tenant_capability
from backend.api.deps import get_session, verify_project_capability
from backend.api.library.common import (
    audit,
    folder_or_404,
    read_context,
    resolve_items,
    write_context,
)
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.modules.library import operations as library
from backend.modules.library.access_view import (
    AccessCheck,
    ItemAccess,
    Vocabulary,
    item_access,
    vocabulary,
)
from backend.modules.library.classification import require_transition_authority
from backend.modules.library.confirmation import confirmation_token
from backend.modules.library.describe import describe_transition
from backend.modules.library.operations import FOLDER, SHORTCUT, AccessTransition, LibraryError
from backend.modules.library.schemas import ItemRefIn
from backend.modules.permissions.data_access.principal_options import list_principals
from backend.modules.permissions.data_access.sharing import owns_private_item

router = APIRouter(prefix="/projects/{project_id}/library", tags=["library"])


class ItemAccessOut(BaseModel):
    access: ItemAccess
    can_manage_folder: bool = False
    can_check_access: bool = False
    folder_settings: dict | None = None
    #: The caller may edit this item's sharing list: they hold the project's
    #: sharing capability, or the item is in their own My files.
    can_share: bool = False
    #: Sharing may also name guests and service accounts (sharing capability only).
    can_share_externally: bool = False


class CheckRequest(BaseModel):
    principal_kind: Literal["user", "service_account", "guest"] = "user"
    principal_id: str = Field(min_length=1, max_length=64)


class FolderScopeIn(BaseModel):
    dimension_id: uuid.UUID
    key_ids: list[uuid.UUID] = Field(min_length=1, max_length=500)


class FolderAccessIn(BaseModel):
    scopes: list[FolderScopeIn] = Field(max_length=50)
    markings: list[uuid.UUID] = Field(max_length=100)
    confirmation_token: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")


class FolderAccessPreview(BaseModel):
    confirmation_token: str
    changed_count: int
    messages: list[str]


def _require_access_check(session, project_id: uuid.UUID, user: AuthUser) -> None:
    """Checking someone else's access needs member management and access.check."""
    verify_project_capability(session, project_id, user, "project.member.manage")
    if not has_tenant_capability(user, "access.check"):
        raise HTTPException(
            status_code=403, detail="This action requires the access.check capability"
        )


def _check_item(session, ctx, item_type: str, item_id: uuid.UUID) -> None:
    resolve_items(session, ctx, [ItemRefIn(type=item_type, id=item_id)], write=False)


@router.get("/items/{item_type}/{item_id}/access", response_model=ItemAccessOut)
def get_item_access(
    project_id: uuid.UUID,
    item_type: str,
    item_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> ItemAccessOut:
    with get_session() as session:
        ctx = read_context(session, project_id, user)
        folder = folder_or_404(session, ctx, item_id, live=False) if item_type == FOLDER else None
        if folder is None:
            _check_item(session, ctx, item_type, item_id)
        authz = verify_project_capability(session, project_id, user, "project.read")
        can_manage = (
            folder is not None
            and "project.settings.write" in authz.capabilities
            and user.principal_kind == "user"
            and user.api_key_id is None
        )
        own = (
            {
                "scopes": [
                    {"dimension_id": clause["dimension_id"], "key_ids": clause["acceptable_keys"]}
                    for clause in folder.scope_requirements
                ],
                "markings": [str(key) for key in folder.markings],
            }
            if can_manage and folder
            else None
        )
        access, _ = item_access(session, project_id, item_type, item_id, actor=ctx.user)
        interactive = (
            folder is None
            and item_type != SHORTCUT
            and user.principal_kind == "user"
            and user.api_key_id is None
            and current_project_branch_id() is None
        )
        governs = interactive and "asset.share.override" in authz.capabilities
        return ItemAccessOut(
            access=access,
            can_manage_folder=can_manage,
            folder_settings=own,
            can_share=governs
            or (interactive and owns_private_item(session, project_id, item_type, item_id)),
            can_share_externally=governs,
            can_check_access=(
                "project.member.manage" in authz.capabilities
                and has_tenant_capability(user, "access.check")
            ),
        )


@router.post("/items/{item_type}/{item_id}/access/check", response_model=AccessCheck)
def check_item_access(
    project_id: uuid.UUID,
    item_type: str,
    item_id: uuid.UUID,
    body: CheckRequest,
    user: AuthUser = Depends(get_current_user),
) -> AccessCheck:
    """Whether a specific person can see the item, and what they lack if not."""
    with get_session() as session:
        ctx = read_context(session, project_id, user)
        _require_access_check(session, project_id, user)
        if item_type == FOLDER:
            folder_or_404(session, ctx, item_id, live=False)
        else:
            _check_item(session, ctx, item_type, item_id)
        _, check = item_access(
            session,
            project_id,
            item_type,
            item_id,
            principal=(body.principal_kind, body.principal_id),
            actor=ctx.user,
        )
        assert check is not None
        return check


@router.get("/access/principals")
def list_check_principals(
    project_id: uuid.UUID, user: AuthUser = Depends(get_current_user)
) -> dict[str, list[dict]]:
    """Who the sharing dialog's access check can be run for, in this project's tenant."""
    with get_session() as session:
        ctx = read_context(session, project_id, user)
        _require_access_check(session, project_id, user)
        return list_principals(session, ctx.project.tenant_id, user.user_id)


@router.get("/access/vocabulary", response_model=Vocabulary)
def get_access_vocabulary(
    project_id: uuid.UUID, user: AuthUser = Depends(get_current_user)
) -> Vocabulary:
    with get_session() as session:
        read_context(session, project_id, user)
        verify_project_capability(session, project_id, user, "project.settings.write")
        return vocabulary(session, project_id, actor=user)


def _settings(body: FolderAccessIn) -> list[dict]:
    return [
        {
            "dimension_id": str(scope.dimension_id),
            "acceptable_keys": [str(k) for k in scope.key_ids],
        }
        for scope in body.scopes
    ]


def _preview(session, ctx, folder, body: FolderAccessIn) -> FolderAccessPreview:
    try:
        transitions = library.set_folder_access(
            session,
            ctx.project_id,
            folder.id,
            scopes=_settings(body),
            markings=body.markings,
            dry_run=True,
            actor=ctx.user,
        )
    except LibraryError as error:
        raise HTTPException(status_code=error.status_code, detail=str(error)) from error
    own_change = AccessTransition(
        count=0,
        from_scopes=folder.scope_requirements,
        from_markings=folder.markings,
        to_scopes=_settings(body),
        to_markings=body.markings,
    )
    try:
        require_transition_authority(session, ctx.project_id, ctx.user, [own_change, *transitions])
    except PermissionError as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    messages = []
    for t in transitions:
        noun = "item" if t.count == 1 else "items"
        effect = describe_transition(session, ctx.project_id, t, actor=ctx.user)
        messages.append(f"{t.count} {noun} {effect}.")
    confirmation = confirmation_token(
        "folder-access",
        {
            "project": ctx.project_id,
            "folder": folder.id,
            "settings": {"scopes": _settings(body), "markings": body.markings},
            "changes": [asdict(change) for change in [own_change, *transitions]],
        },
    )
    return FolderAccessPreview(
        confirmation_token=confirmation,
        changed_count=sum(t.count for t in transitions),
        messages=messages,
    )


@router.post("/folders/{folder_id}/access/preview", response_model=FolderAccessPreview)
def preview_folder_access(
    project_id: uuid.UUID,
    folder_id: uuid.UUID,
    body: FolderAccessIn,
    user: AuthUser = Depends(get_current_user),
) -> FolderAccessPreview:
    with get_session() as session:
        ctx = write_context(session, project_id, user, capability="project.settings.write")
        folder = folder_or_404(session, ctx, folder_id)
        return _preview(session, ctx, folder, body)


@router.put("/folders/{folder_id}/access", response_model=FolderAccessPreview)
def set_folder_access(
    request: Request,
    project_id: uuid.UUID,
    folder_id: uuid.UUID,
    body: FolderAccessIn,
    user: AuthUser = Depends(get_current_user),
) -> FolderAccessPreview:
    with get_session() as session:
        ctx = write_context(session, project_id, user, capability="project.settings.write")
        folder = folder_or_404(session, ctx, folder_id)
        preview = _preview(session, ctx, folder, body)
        if preview.changed_count and body.confirmation_token != preview.confirmation_token:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={"code": "confirm_access_change", "preview": preview.model_dump()},
            )
        try:
            library.set_folder_access(
                session,
                project_id,
                folder.id,
                scopes=_settings(body),
                markings=body.markings,
                actor=ctx.user,
            )
        except LibraryError as error:
            raise HTTPException(status_code=error.status_code, detail=str(error)) from error
        audit(
            session,
            request,
            ctx,
            "library.folder.access",
            target_type="folder",
            target_id=folder.id,
            details={
                "scopes": _settings(body),
                "markings": [str(m) for m in body.markings],
                "items_changed": preview.changed_count,
            },
        )
        session.commit()
        return preview
