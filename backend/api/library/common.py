"""Shared request handling for the Library routes."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from fastapi import HTTPException, Request, status
from sqlmodel import Session, col, select

from backend.api.deps import (
    ProjectPolicyOperation,
    parse_actor,
    verify_project_access,
    verify_project_capability,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.core.auth.asset_capability import require_assets_write
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import current_project_branch_id, visible_scoped_row_or_none
from backend.core.ops.audit_log import record_event
from backend.models.assets.folders import AssetFolder, AssetShortcut
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind, get_kind, model_for
from backend.modules.library import operations as library
from backend.modules.library.my_files import person_id
from backend.modules.library.operations import FOLDER, SHORTCUT, ItemRef
from backend.modules.library.schemas import ItemRefIn

PLACED_KINDS = frozenset(
    {
        AssetKind.DATATABLE.value,
        AssetKind.MODEL.value,
        AssetKind.DOCUMENT.value,
        AssetKind.FILE.value,
        AssetKind.VIDEO.value,
        AssetKind.NETWORK_MAPPING.value,
        AssetKind.DOCUMENT_WORKSPACE.value,
        AssetKind.VIDEO_WORKSPACE.value,
        AssetKind.NETWORK_WORKSPACE.value,
        AssetKind.SPREADSHEET_WORKSPACE.value,
        AssetKind.APP_WORKSPACE.value,
        AssetKind.PUBLISHED_DATASET.value,
        AssetKind.TRANSFORM.value,
        AssetKind.WORKFLOW_AUTOMATION.value,
    }
)
MAX_BATCH = 5000


@dataclass
class LibraryContext:
    project: Project
    user: AuthUser
    user_id: uuid.UUID | None

    @property
    def project_id(self) -> uuid.UUID:
        return self.project.id


def read_context(session: Session, project_id: uuid.UUID, user: AuthUser) -> LibraryContext:
    project = verify_project_access(session, project_id, user, capability="asset.read.metadata")
    verify_project_export_controls(
        session, project_id, user=user, operation=ProjectPolicyOperation.ASSET_READ_METADATA
    )
    verify_project_capability(session, project_id, user, "project.read")
    return LibraryContext(project, user, person_id(user))


def refused(error: library.LibraryError) -> HTTPException:
    """The HTTP response for a Library change the database refused."""
    return HTTPException(status_code=error.status_code, detail=str(error))


def require_main_checkout() -> None:
    """Folders are governance settings: they change on Main only."""
    if current_project_branch_id() is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Folders can only be changed on Main. Switch to Main to organize the Library.",
        )


def write_context(
    session: Session,
    project_id: uuid.UUID,
    user: AuthUser,
    *,
    capability: str = "asset.write.content",
) -> LibraryContext:
    require_main_checkout()
    project = verify_project_access(session, project_id, user, capability=capability)
    verify_project_irb_active(
        session, project_id, operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT
    )
    verify_project_export_controls(
        session, project_id, user=user, operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT
    )
    verify_project_capability(session, project_id, user, "project.read")
    return LibraryContext(project, user, person_id(user))


def folder_or_404(
    session: Session,
    ctx: LibraryContext,
    folder_id: uuid.UUID | str,
    *,
    live: bool = True,
    persist_new_root: bool = False,
) -> AssetFolder:
    """A folder of the project the caller can see; ``root`` names the project root."""
    if folder_id == "root":
        folder = session.exec(
            select(AssetFolder).where(
                col(AssetFolder.project_id) == ctx.project_id,
                col(AssetFolder.parent_id).is_(None),
            )
        ).one_or_none()
        if folder is None:
            root_id = library.project_root(session, ctx.project_id, actor=ctx.user)
            # A read response must not expose a root ID that disappears when
            # its read-only request session closes. Write routes retain their
            # transaction so root creation stays atomic with the requested edit.
            if persist_new_root:
                session.commit()
            folder = session.get(AssetFolder, root_id)
    else:
        folder = session.get(AssetFolder, folder_id)
    if (
        folder is None
        or folder.project_id != ctx.project_id
        or folder.purged_at is not None
        or (live and folder.trashed_at is not None)
    ):
        raise HTTPException(status_code=404, detail="Folder not found")
    return folder


def parse_folder_param(value: str) -> uuid.UUID | str:
    if value == "root":
        return value
    try:
        return uuid.UUID(value)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="Folder not found") from exc


def resolve_items(
    session: Session, ctx: LibraryContext, items: Sequence[ItemRefIn], *, write: bool = True
) -> list[ItemRef]:
    """Check the caller can see (and for writes, change) every named item.

    A hidden item and a missing item are the same 404, so a request cannot probe
    for items the caller cannot see.
    """
    if not items:
        raise HTTPException(status_code=422, detail="Select at least one item")
    if len(items) > MAX_BATCH:
        raise HTTPException(status_code=413, detail=f"At most {MAX_BATCH} items per request")
    seen: set[tuple[str, uuid.UUID]] = set()
    resolved: list[ItemRef] = []
    folders: list[uuid.UUID] = []
    assets_by_kind: dict[AssetKind, list[uuid.UUID]] = {}
    for item in items:
        key = (item.type, item.id)
        if key in seen:
            continue
        seen.add(key)
        if item.type == FOLDER:
            folder = session.get(AssetFolder, item.id)
            if folder is None or folder.project_id != ctx.project_id or folder.purged_at:
                raise HTTPException(status_code=404, detail="Item not found")
            if folder.parent_id is None:
                raise HTTPException(status_code=422, detail="The Library root cannot be changed")
            folders.append(folder.id)
        elif item.type == SHORTCUT:
            shortcut = session.get(AssetShortcut, item.id)
            if shortcut is None or shortcut.project_id != ctx.project_id:
                raise HTTPException(status_code=404, detail="Item not found")
        else:
            if item.type not in PLACED_KINDS:
                raise HTTPException(status_code=422, detail=f"{item.type} is not a Library item")
            row = visible_scoped_row_or_none(session, model_for(item.type), item.id)
            if row is None or getattr(row, "project_id", None) != ctx.project_id:
                raise HTTPException(status_code=404, detail="Item not found")
            assets_by_kind.setdefault(AssetKind(item.type), []).append(item.id)
        resolved.append(ItemRef(item.type, item.id))
    if write and assets_by_kind:
        _require_asset_writes(session, ctx, assets_by_kind)
    if write and folders and library.unchangeable(session, ctx.project_id, folders=folders):
        # Changing a folder changes everything below it, hidden items included.
        # The folder itself is visible, so say why instead of claiming it is gone.
        raise HTTPException(
            status_code=403,
            detail="This folder contains items you don't have permission to change.",
        )
    return resolved


def _require_asset_writes(
    session: Session, ctx: LibraryContext, assets_by_kind: dict[AssetKind, list[uuid.UUID]]
) -> None:
    """Every named asset admits ``write``; one statement per kind, 404 otherwise."""
    verify_project_capability(
        session, ctx.project_id, ctx.user, "asset.write.content", detail="Item not found"
    )
    for kind, asset_ids in assets_by_kind.items():
        require_assets_write(
            session,
            project_id=ctx.project_id,
            asset_kind=kind,
            asset_ids=asset_ids,
        )


def item_label(session: Session, ref: ItemRef) -> str:
    if ref.type == FOLDER:
        row: Any = session.get(AssetFolder, ref.id)
        return row.name if row else str(ref.id)
    if ref.type == SHORTCUT:
        return str(ref.id)
    row = session.get(model_for(ref.type), ref.id)
    return str(getattr(row, get_kind(ref.type).name_column, ref.id)) if row else str(ref.id)


def audit(
    session: Session,
    request: Request,
    ctx: LibraryContext,
    event_type: str,
    *,
    target_type: str,
    target_id: uuid.UUID | None,
    details: dict[str, Any],
) -> None:
    record_event(
        session=session,
        event_type=event_type,
        actor=ctx.user,
        target_type=target_type,
        target_id=str(target_id) if target_id else None,
        ip_address=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
        details={"project_id": str(ctx.project_id), **details},
    )


def actor_id(user: AuthUser) -> uuid.UUID:
    return parse_actor(user)
