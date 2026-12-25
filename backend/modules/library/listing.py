"""A folder's contents, paged and sorted: folders first, then assets and shortcuts."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlmodel import Session, col, func, select

from backend.core.auth.base import AuthUser
from backend.models.assets.folders import AssetFolder, AssetFolderPlacement, AssetShortcut
from backend.modules.assets import AssetKind, SortDirection, SortField, count_project_assets
from backend.modules.assets.placement_scope import PlacementScope
from backend.modules.assets.workspace_project_listing import (
    hydrate_asset_rows,
    list_project_asset_rows,
)
from backend.modules.library import items as item_builders
from backend.modules.library.schemas import FolderCounts, LibraryItem, ShortcutTarget, SortKey

_ASSET_SORT = {
    "name": SortField.NAME,
    "modified": SortField.UPDATED_AT,
    "created": SortField.CREATED_AT,
    "size": SortField.SIZE,
    "kind": SortField.KIND,
}


@dataclass(frozen=True)
class ListingRequest:
    project_id: uuid.UUID
    user_id: uuid.UUID | None
    sort: SortKey = "name"
    direction: str = "asc"
    limit: int = 100
    offset: int = 0
    kinds: tuple[AssetKind, ...] | None = None


def _placed_kinds(
    session: Session, request: ListingRequest, folder_id: uuid.UUID
) -> tuple[AssetKind, ...]:
    if request.kinds is not None:
        return request.kinds
    # The same visible placement rows constrain the canonical candidate query.
    # Empty kinds need no asset-table plan, read policy or enrichment work.
    rows = session.exec(
        select(AssetFolderPlacement.asset_kind)
        .where(
            col(AssetFolderPlacement.project_id) == request.project_id,
            col(AssetFolderPlacement.folder_id) == folder_id,
            col(AssetFolderPlacement.trashed_at).is_(None),
            col(AssetFolderPlacement.purged_at).is_(None),
        )
        .distinct()
    )
    return tuple(AssetKind(kind) for kind in rows)


def _folder_order(sort: SortKey, direction: str) -> list[Any]:
    descending = direction == "desc"
    if sort in ("modified", "created"):
        column = col(AssetFolder.updated_at if sort == "modified" else AssetFolder.created_at)
        keys: list[Any] = [column.desc() if descending else column.asc()]
    else:
        lowered = col(AssetFolder.name_key)
        keys = [lowered.desc() if descending else lowered.asc()]
    return [*keys, col(AssetFolder.id)]


def child_folders(folder_id: uuid.UUID) -> tuple[Any, ...]:
    """Live folders directly below ``folder_id``. My files has its own rail entry,
    so it never appears among the root's children."""
    return (
        col(AssetFolder.parent_id) == folder_id,
        col(AssetFolder.trashed_at).is_(None),
        col(AssetFolder.kind) != "personal",
    )


def _subfolder_flags(session: Session, parents: list[uuid.UUID]) -> set[uuid.UUID]:
    if not parents:
        return set()
    rows = session.exec(
        select(AssetFolder.parent_id)
        .where(
            col(AssetFolder.parent_id).in_(parents),
            col(AssetFolder.trashed_at).is_(None),
            col(AssetFolder.kind) != "personal",
        )
        .distinct()
    )
    return {parent for parent in rows if parent is not None}


def _shortcut_targets(
    session: Session, shortcuts: list[AssetShortcut]
) -> dict[uuid.UUID, ShortcutTarget]:
    """Targets the caller can see; a shortcut whose target is hidden is dropped."""
    if not shortcuts:
        return {}
    folder_ids = [s.target_id for s in shortcuts if s.target_kind == "folder"]
    folders = {
        row.id: row
        for row in session.exec(
            select(AssetFolder).where(
                col(AssetFolder.id).in_(folder_ids), col(AssetFolder.trashed_at).is_(None)
            )
        )
    }
    names = item_builders.asset_names(
        session, [(s.target_kind, s.target_id) for s in shortcuts if s.target_kind != "folder"]
    )
    targets: dict[uuid.UUID, ShortcutTarget] = {}
    for shortcut in shortcuts:
        if shortcut.target_kind == "folder":
            folder = folders.get(shortcut.target_id)
            if folder is not None:
                targets[shortcut.id] = ShortcutTarget(
                    type="folder", id=folder.id, name=folder.name, folder_id=folder.parent_id
                )
        else:
            name = names.get((shortcut.target_kind, shortcut.target_id))
            if name is not None:
                targets[shortcut.id] = ShortcutTarget(
                    type=shortcut.target_kind, id=shortcut.target_id, name=name
                )
    return targets


def folder_counts(session: Session, request: ListingRequest, folder_id: uuid.UUID) -> FolderCounts:
    folders = session.exec(
        select(func.count()).select_from(AssetFolder).where(*child_folders(folder_id))
    ).one()
    assets = count_project_assets(
        session,
        request.project_id,
        kinds=_placed_kinds(session, request, folder_id),
        placement=PlacementScope(request.project_id, folder_id=folder_id),
    )
    shortcuts = session.exec(
        select(func.count())
        .select_from(AssetShortcut)
        .where(col(AssetShortcut.folder_id) == folder_id, col(AssetShortcut.trashed_at).is_(None))
    ).one()
    return FolderCounts(folders=folders, items=assets + shortcuts)


def _merge_key(sort: SortKey, name: str, modified: datetime, created: datetime, kind: str):
    if sort == "modified":
        return (modified,)
    if sort == "created":
        return (created,)
    if sort == "kind":
        return (kind, name.casefold())
    return (name.casefold(),)


def list_children(
    session: Session, request: ListingRequest, folder_id: uuid.UUID, user: AuthUser
) -> tuple[list[LibraryItem], bool]:
    """One page of ``folder_id``'s contents and whether more follow it."""
    offset, limit = request.offset, request.limit
    folder_total = session.exec(
        select(func.count()).select_from(AssetFolder).where(*child_folders(folder_id))
    ).one()
    folder_rows: Sequence[AssetFolder] = []
    if offset < folder_total:
        folder_rows = session.exec(
            select(AssetFolder)
            .where(*child_folders(folder_id))
            .order_by(*_folder_order(request.sort, request.direction))
            .offset(offset)
            .limit(limit)
        ).all()
    remaining = limit - len(folder_rows)
    asset_offset = max(0, offset - folder_total)
    window = remaining + 1 if remaining > 0 else 0
    asset_start = 0

    asset_rows: list[dict] = []
    shortcut_pairs: list[tuple[AssetShortcut, ShortcutTarget]] = []
    if window:
        shortcuts = session.exec(
            select(AssetShortcut).where(
                col(AssetShortcut.folder_id) == folder_id, col(AssetShortcut.trashed_at).is_(None)
            )
        ).all()
        targets = _shortcut_targets(session, list(shortcuts))
        shortcut_pairs = [(s, targets[s.id]) for s in shortcuts if s.id in targets]
        # At most one slot per shortcut can precede this asset window. Skip
        # the asset prefix that cannot possibly land on the requested page.
        # Fetching every earlier asset made deep scrolling quadratic.
        asset_start = max(0, asset_offset - len(shortcut_pairs))
        asset_rows = list_project_asset_rows(
            session,
            request.project_id,
            kinds=_placed_kinds(session, request, folder_id),
            sort=_ASSET_SORT[request.sort],
            direction=SortDirection(request.direction),
            limit=window + len(shortcut_pairs),
            offset=asset_start,
            placement=PlacementScope(request.project_id, folder_id=folder_id),
        )

    entries: list[tuple[tuple, str, Any]] = []
    for row in asset_rows:
        entries.append(
            (
                _merge_key(
                    request.sort, row["name"], row["updated_at"], row["created_at"], row["kind"]
                ),
                "asset",
                row,
            )
        )
    for shortcut, target in shortcut_pairs:
        name = shortcut.name_override or target.name
        entries.append(
            (
                _merge_key(
                    request.sort, name, shortcut.updated_at, shortcut.created_at, "shortcut"
                ),
                "shortcut",
                (shortcut, target),
            )
        )
    entries.sort(key=lambda entry: entry[0], reverse=request.direction == "desc")
    if remaining > 0:
        merged_offset = asset_offset - asset_start
        page = entries[merged_offset : merged_offset + remaining]
        has_more = len(entries) > merged_offset + remaining
    else:
        page = []
        has_more = folder_total > offset + len(folder_rows) or _has_assets(
            session, request, folder_id
        )

    chosen_rows = [entry[2] for entry in page if entry[1] == "asset"]
    # Library rows render identity and previews. Lineage is inspected on the
    # item's Info page; walking its upstream graph blocks large folders.
    descriptors = hydrate_asset_rows(
        session, request.project_id, chosen_rows, include_lineage=False
    )
    by_ref = {(d.kind.value, d.id): d for d in descriptors}
    asset_refs = list(by_ref)
    shortcut_ids = [entry[2][0].id for entry in page if entry[1] == "shortcut"]
    starred = (
        item_builders.starred_refs(
            session,
            project_id=request.project_id,
            user_id=request.user_id,
            assets=asset_refs,
            folders=[row.id for row in folder_rows],
            shortcuts=shortcut_ids,
        )
        if request.user_id
        else set()
    )
    placements = item_builders.placements_for(session, request.project_id, asset_refs)
    subfolders = _subfolder_flags(session, [row.id for row in folder_rows])

    items: list[LibraryItem] = [
        item_builders.folder_item(
            row, starred=("folder", row.id) in starred, has_subfolders=row.id in subfolders
        )
        for row in folder_rows
    ]
    for _key, kind, payload in page:
        if kind == "asset":
            descriptor = by_ref[(payload["kind"], payload["id"])]
            items.append(
                item_builders.asset_item(
                    descriptor,
                    starred=(descriptor.kind.value, descriptor.id) in starred,
                    placement=placements.get((descriptor.kind.value, descriptor.id)),
                )
            )
        else:
            shortcut, target = payload
            items.append(
                item_builders.shortcut_item(
                    shortcut, target, starred=("shortcut", shortcut.id) in starred
                )
            )
    return items, has_more


def _has_assets(session: Session, request: ListingRequest, folder_id: uuid.UUID) -> bool:
    return bool(
        list_project_asset_rows(
            session,
            request.project_id,
            kinds=_placed_kinds(session, request, folder_id),
            limit=1,
            placement=PlacementScope(request.project_id, folder_id=folder_id),
        )
    ) or bool(
        session.exec(
            select(AssetShortcut.id)
            .where(
                col(AssetShortcut.folder_id) == folder_id, col(AssetShortcut.trashed_at).is_(None)
            )
            .limit(1)
        ).first()
    )
