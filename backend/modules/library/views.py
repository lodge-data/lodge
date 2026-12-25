"""Trash, Starred, Recent and search: lists that cut across folders."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

import sqlalchemy as sa
from sqlmodel import Session, col, select

from backend.models.assets.bookmarks import UserAssetBookmark
from backend.models.assets.folders import (
    AssetFolder,
    AssetFolderPlacement,
    AssetShortcut,
    LibraryRecent,
    LibraryStar,
)
from backend.modules.assets import AssetKind, SortDirection
from backend.modules.assets.placement_scope import PlacementScope, folder_descendants
from backend.modules.assets.workspace_project_listing import (
    hydrate_asset_rows,
    list_project_asset_rows,
)
from backend.modules.library import items as item_builders
from backend.modules.library.listing import (
    _ASSET_SORT,
    _folder_order,
    _shortcut_targets,
    _subfolder_flags,
)
from backend.modules.library.paths import FolderIndex
from backend.modules.library.schemas import LibraryItem, SortKey
from backend.modules.ontology.entity_survivors import fold_targets

_EPOCH = datetime.min.replace(tzinfo=timezone.utc)


@dataclass(frozen=True)
class ViewRequest:
    project_id: uuid.UUID
    user_id: uuid.UUID | None
    limit: int = 100
    offset: int = 0


def _hydrate(
    session: Session,
    request: ViewRequest,
    ordered: list[tuple[str, str, uuid.UUID]],
    *,
    include_archived: bool = False,
) -> list[LibraryItem]:
    """Turn ``(item_type, type, id)`` triples into items, preserving their order.

    Entries whose item the caller cannot see are dropped, which is what a policy
    on the underlying tables does to the rows loaded here.
    """
    folder_ids = [i for t, _kind, i in ordered if t == "folder"]
    shortcut_ids = [i for t, _kind, i in ordered if t == "shortcut"]
    asset_refs = [(kind, i) for t, kind, i in ordered if t == "asset"]
    folders = {
        row.id: row
        for row in session.exec(select(AssetFolder).where(col(AssetFolder.id).in_(folder_ids)))
    }
    shortcuts = {
        row.id: row
        for row in session.exec(
            select(AssetShortcut).where(col(AssetShortcut.id).in_(shortcut_ids))
        )
    }
    targets = _shortcut_targets(session, list(shortcuts.values()))
    rows = (
        list_project_asset_rows(
            session,
            request.project_id,
            asset_refs=set(asset_refs),
            include_archived=include_archived,
            limit=len(asset_refs),
        )
        if asset_refs
        else []
    )
    descriptors = {
        (d.kind.value, d.id): d
        for d in hydrate_asset_rows(session, request.project_id, rows, include_lineage=False)
    }
    starred = (
        item_builders.starred_refs(
            session,
            project_id=request.project_id,
            user_id=request.user_id,
            assets=list(descriptors),
            folders=list(folders),
            shortcuts=list(shortcuts),
        )
        if request.user_id
        else set()
    )
    placements = item_builders.placements_for(session, request.project_id, list(descriptors))
    index = FolderIndex.load(
        session,
        request.project_id,
        [row.parent_id for row in folders.values() if row.parent_id]
        + [row.folder_id for row in shortcuts.values()]
        + [row.folder_id for row in placements.values()],
    )
    subfolders = _subfolder_flags(session, list(folders))
    items: list[LibraryItem] = []
    for item_type, kind, item_id in ordered:
        if item_type == "folder" and item_id in folders:
            items.append(
                item_builders.folder_item(
                    folders[item_id],
                    starred=("folder", item_id) in starred,
                    has_subfolders=item_id in subfolders,
                    index=index,
                )
            )
        elif item_type == "shortcut" and item_id in shortcuts and item_id in targets:
            items.append(
                item_builders.shortcut_item(
                    shortcuts[item_id],
                    targets[item_id],
                    starred=("shortcut", item_id) in starred,
                    index=index,
                )
            )
        elif item_type == "asset" and (kind, item_id) in descriptors:
            items.append(
                item_builders.asset_item(
                    descriptors[(kind, item_id)],
                    starred=(kind, item_id) in starred,
                    placement=placements.get((kind, item_id)),
                    index=index,
                )
            )
    return items


def list_trash(session: Session, request: ViewRequest) -> tuple[list[LibraryItem], bool]:
    span = request.offset + request.limit + 1
    entries: list[tuple[datetime, str, str, uuid.UUID]] = []
    entries += [
        (row.trashed_at or _EPOCH, "folder", "folder", row.id)
        for row in session.exec(
            select(AssetFolder)
            .where(
                col(AssetFolder.project_id) == request.project_id,
                col(AssetFolder.trash_root).is_(True),
                col(AssetFolder.purged_at).is_(None),
            )
            .order_by(col(AssetFolder.trashed_at).desc())
            .limit(span)
        )
    ]
    entries += [
        (row.trashed_at or _EPOCH, "asset", row.asset_kind, row.logical_asset_id)
        for row in session.exec(
            select(AssetFolderPlacement)
            .where(
                col(AssetFolderPlacement.project_id) == request.project_id,
                col(AssetFolderPlacement.trash_root).is_(True),
                col(AssetFolderPlacement.purged_at).is_(None),
            )
            .order_by(col(AssetFolderPlacement.trashed_at).desc())
            .limit(span)
        )
    ]
    entries += [
        (row.trashed_at or _EPOCH, "shortcut", "shortcut", row.id)
        for row in session.exec(
            select(AssetShortcut)
            .where(
                col(AssetShortcut.project_id) == request.project_id,
                col(AssetShortcut.trash_root).is_(True),
            )
            .order_by(col(AssetShortcut.trashed_at).desc())
            .limit(span)
        )
    ]
    entries.sort(key=lambda entry: entry[0], reverse=True)
    window = entries[request.offset : request.offset + request.limit]
    items = _hydrate(
        session,
        request,
        [(kind, sub, item_id) for _at, kind, sub, item_id in window],
        include_archived=True,
    )
    return items, len(entries) > request.offset + request.limit


def _starred_on_survivors(
    session: Session,
    project_id: uuid.UUID,
    entries: list[tuple[datetime, str, str, uuid.UUID]],
) -> list[tuple[datetime, str, str, uuid.UUID]]:
    """Starred assets with a merged-away entity listed as its survivor.

    The survivor appears once, at its own star when the user starred it too.
    A restricted duplicate keeps its own entry (``fold_targets``).
    """
    entity_ids = {item_id for _at, _item, kind, item_id in entries if kind == "entity"}
    if not entity_ids:
        return entries
    target = fold_targets(session, project_id=project_id, entity_ids=entity_ids)
    presented: dict[tuple[str, uuid.UUID], tuple[datetime, str, str, uuid.UUID]] = {}
    for at, item_type, kind, item_id in entries:
        shown_id = target.get(item_id, item_id) if kind == "entity" else item_id
        if (kind, shown_id) in presented and item_id != shown_id:
            continue
        presented[(kind, shown_id)] = (at, item_type, kind, shown_id)
    return list(presented.values())


def list_starred(session: Session, request: ViewRequest) -> tuple[list[LibraryItem], bool]:
    assert request.user_id is not None
    span = request.offset + request.limit + 1
    entries: list[tuple[datetime, str, str, uuid.UUID]] = []
    starred_assets = [
        (row.created_at or _EPOCH, "asset", row.asset_kind, row.asset_id)
        for row in session.exec(
            select(UserAssetBookmark)
            .join(
                AssetFolderPlacement,
                sa.and_(
                    col(AssetFolderPlacement.asset_kind) == col(UserAssetBookmark.asset_kind),
                    col(AssetFolderPlacement.logical_asset_id) == col(UserAssetBookmark.asset_id),
                ),
            )
            .where(
                col(UserAssetBookmark.user_id) == request.user_id,
                col(AssetFolderPlacement.project_id) == request.project_id,
                col(AssetFolderPlacement.trashed_at).is_(None),
            )
            .order_by(col(UserAssetBookmark.created_at).desc())
            .limit(span)
        )
    ]
    entries += _starred_on_survivors(session, request.project_id, starred_assets)
    entries += [
        (row.created_at or _EPOCH, row.item_type, row.item_type, row.item_id)
        for row in session.exec(
            select(LibraryStar)
            .where(
                col(LibraryStar.project_id) == request.project_id,
                col(LibraryStar.user_id) == request.user_id,
            )
            .order_by(col(LibraryStar.created_at).desc())
            .limit(span)
        )
    ]
    entries.sort(key=lambda entry: entry[0], reverse=True)
    window = entries[request.offset : request.offset + request.limit]
    items = _hydrate(session, request, [(kind, sub, item_id) for _at, kind, sub, item_id in window])
    return [item for item in items if item.trashed_at is None], len(entries) > (
        request.offset + request.limit
    )


def list_recent(session: Session, request: ViewRequest) -> tuple[list[LibraryItem], bool]:
    assert request.user_id is not None
    rows = session.exec(
        select(LibraryRecent)
        .where(
            col(LibraryRecent.project_id) == request.project_id,
            col(LibraryRecent.user_id) == request.user_id,
        )
        .order_by(col(LibraryRecent.opened_at).desc())
        .offset(request.offset)
        .limit(request.limit + 1)
    ).all()
    window = rows[: request.limit]
    ordered = [
        (
            row.item_type if row.item_type in ("folder", "shortcut") else "asset",
            row.item_type,
            row.item_id,
        )
        for row in window
    ]
    items = _hydrate(session, request, ordered)
    return [item for item in items if item.trashed_at is None], len(rows) > request.limit


def record_recent(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    user_id: uuid.UUID,
    item_type: str,
    item_id: uuid.UUID,
) -> None:
    statement = sa.text(
        "INSERT INTO library_recents "
        "(tenant_id, project_id, user_id, item_type, item_id, opened_at) "
        "VALUES (:tenant, :project, :user, :type, :id, now()) "
        "ON CONFLICT (project_id, user_id, item_type, item_id) DO UPDATE SET opened_at = now()"
    )
    session.execute(
        statement,
        {
            "tenant": tenant_id,
            "project": project_id,
            "user": user_id,
            "type": item_type,
            "id": item_id,
        },
    )
    session.execute(
        sa.text(
            "DELETE FROM library_recents WHERE project_id = :project AND user_id = :user "
            "AND (item_type, item_id) IN (SELECT item_type, item_id FROM library_recents "
            "WHERE project_id = :project AND user_id = :user "
            "ORDER BY opened_at DESC OFFSET 500)"
        ),
        {"project": project_id, "user": user_id},
    )


@dataclass(frozen=True)
class SearchFilters:
    q: str
    sort: SortKey = "name"
    direction: str = "asc"
    folder_id: uuid.UUID | None = None
    kinds: tuple[AssetKind, ...] | None = None
    owner_id: uuid.UUID | None = None
    modified_after: datetime | None = None
    modified_before: datetime | None = None


def search_library(
    session: Session, request: ViewRequest, filters: SearchFilters
) -> tuple[list[LibraryItem], bool]:
    """Every live item of the project whose name matches, each with its folder path."""
    span = request.offset + request.limit + 1
    needle = filters.q.strip()
    folder_matches: list[uuid.UUID] = []
    if needle and (filters.kinds is None):
        escaped = needle.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        folder_stmt = (
            select(AssetFolder.id)
            .where(
                col(AssetFolder.project_id) == request.project_id,
                col(AssetFolder.parent_id).is_not(None),
                col(AssetFolder.trashed_at).is_(None),
                col(AssetFolder.kind) != "personal",
                col(AssetFolder.name).ilike(f"%{escaped}%", escape="\\"),
            )
            .order_by(*_folder_order(filters.sort, filters.direction))
            .limit(span)
        )
        if filters.folder_id is not None:
            tree = folder_descendants(request.project_id, filters.folder_id)
            folder_stmt = folder_stmt.where(col(AssetFolder.id).in_(sa.select(tree.c.id)))
        if filters.owner_id is not None:
            folder_stmt = folder_stmt.where(col(AssetFolder.created_by) == filters.owner_id)
        if filters.modified_after is not None:
            folder_stmt = folder_stmt.where(col(AssetFolder.updated_at) >= filters.modified_after)
        if filters.modified_before is not None:
            folder_stmt = folder_stmt.where(col(AssetFolder.updated_at) < filters.modified_before)
        folder_matches = list(session.exec(folder_stmt))
    freshness = (
        (filters.modified_after, filters.modified_before)
        if filters.modified_after or filters.modified_before
        else None
    )
    asset_rows = list_project_asset_rows(
        session,
        request.project_id,
        kinds=filters.kinds,
        owner_id=filters.owner_id,
        freshness=freshness,
        q=needle or None,
        sort=_ASSET_SORT[filters.sort],
        direction=SortDirection(filters.direction),
        limit=span,
        offset=0,
        placement=PlacementScope(
            request.project_id,
            folder_id=filters.folder_id,
            descendants=filters.folder_id is not None,
        ),
    )
    ordered = [("folder", "folder", i) for i in folder_matches] + [
        ("asset", row["kind"], row["id"]) for row in asset_rows
    ]
    window = ordered[request.offset : request.offset + request.limit]
    items = _hydrate(session, request, window)
    return items, len(ordered) > request.offset + request.limit
