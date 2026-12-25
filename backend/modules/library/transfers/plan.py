"""Freeze a complete governed folder selection into bounded durable plan pages."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

from sqlmodel import Session

from backend.core.auth.asset_capability import verify_project_capability
from backend.core.auth.base import AuthUser
from backend.models.assets.folders import AssetFolder, AssetFolderPlacement
from backend.modules.library.listing import ListingRequest, list_children
from backend.modules.library.operations import ItemRef
from backend.modules.library.transfers.admission import (
    assert_complete_columns,
    assert_transfer_format,
    project_admission,
    source_or_404,
)
from backend.modules.library.transfers.control import TransferControl


def _parent(session: Session, project_id: uuid.UUID, source: ItemRef) -> uuid.UUID | None:
    if source.type == "folder":
        folder = session.get(AssetFolder, source.id)
        return folder.parent_id if folder is not None else None
    if source.type == "shortcut":
        from backend.models.assets.folders import AssetShortcut

        shortcut = session.get(AssetShortcut, source.id)
        return shortcut.folder_id if shortcut is not None else None
    placement = session.get(AssetFolderPlacement, (project_id, source.type, source.id))
    return placement.folder_id if placement is not None else None


def _roots(session: Session, project_id: uuid.UUID, selected: list[ItemRef]) -> list[ItemRef]:
    """An ancestor selection already includes its descendants exactly once."""
    folders = {ref.id for ref in selected if ref.type == "folder"}
    result = []
    for ref in selected:
        parent = _parent(session, project_id, ref)
        visited = set()
        covered = False
        while parent is not None:
            if parent in folders:
                covered = True
                break
            if parent in visited:
                raise ValueError("The source folder tree contains a cycle")
            visited.add(parent)
            row = session.get(AssetFolder, parent)
            parent = row.parent_id if row is not None else None
        if not covered:
            result.append(ref)
    return result


def archive_segment(name: str, identity: uuid.UUID) -> str:
    """Generate a safe ZIP member label; retain the original name in the plan."""
    label = "".join("_" if ord(char) < 32 or char in '/\\<>:"|?*' else char for char in name)
    label = label.rstrip(" .")
    if not label or label in (".", "..") or len(label.encode("utf-8")) > 180:
        label = "Item"
    # A stable identity also prevents equal names from overwriting ZIP members.
    return f"{identity.hex} {label}"


def _children(
    session: Session,
    request: ListingRequest,
    folder: ItemRef,
    prefix: str,
    user: AuthUser,
    control: TransferControl,
) -> Iterator[tuple[ItemRef, ItemRef | None, str]]:
    from dataclasses import replace

    offset = 0
    while True:
        control.poll()
        page, more = list_children(session, replace(request, offset=offset), folder.id, user)
        for child in page:
            yield ItemRef(child.type, child.id), folder, prefix
        offset += len(page)
        if not more:
            return
        if not page:
            raise RuntimeError("The source folder changed while its contents were read")


def build_plan(
    session: Session,
    project_id: uuid.UUID,
    user: AuthUser,
    request: dict[str, Any],
    control: TransferControl,
) -> None:
    if not control.start_plan():
        return
    copying = request["operation"] == "copy"
    project_admission(session, project_id, user, copy=copying)
    verify_project_capability(session, project_id, user, "project.read")
    selected = list(
        dict.fromkeys(ItemRef(item["type"], uuid.UUID(item["id"])) for item in request["items"])
    )
    pages: list[Iterator[tuple[ItemRef, ItemRef | None, str]]] = [
        iter((ref, None, "") for ref in _roots(session, project_id, selected))
    ]
    listing = ListingRequest(
        project_id=project_id,
        user_id=uuid.UUID(user.user_id) if user.principal_kind == "user" else None,
        limit=1000,
    )
    seen: set[ItemRef] = set()
    batch: list[dict[str, Any]] = []
    ordinal = 0
    while pages:
        control.poll(label="Inspecting selected items")
        try:
            source, parent, prefix = next(pages[-1])
        except StopIteration:
            pages.pop()
            continue
        if source in seen:
            continue
        seen.add(source)
        row = source_or_404(session, project_id, user, source, copy=copying)
        assert_transfer_format(source, row, copy=copying)
        assert_complete_columns(session, source, row, copy=copying)
        if source.type == "shortcut":
            name = row.name_override or "Shortcut"
        elif source.type == "folder":
            name = row.name
        else:
            from backend.modules.assets import get_kind

            name = str(getattr(row, get_kind(source.type).name_column))
        relative = prefix + source.type + " " + archive_segment(name, source.id)
        batch.append(
            {
                "ordinal": ordinal,
                "source_type": source.type,
                "source_id": source.id,
                "parent_type": parent.type if parent else None,
                "parent_id": parent.id if parent else None,
                "name": name,
                "relative_path": relative,
            }
        )
        ordinal += 1
        if len(batch) == 200:
            control.append_plan(batch)
            batch = []
        if source.type == "folder":
            pages.append(_children(session, listing, source, relative + "/", user, control))
    control.append_plan(batch)
    control.finish_plan()
