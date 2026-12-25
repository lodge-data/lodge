"""Build Library list items from folder rows, shortcut rows and asset descriptors."""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Sequence
from datetime import datetime, timedelta, timezone
from typing import cast

import sqlalchemy as sa
from sqlmodel import Session, col, select

from backend.models.assets.folders import (
    AssetFolder,
    AssetFolderPlacement,
    AssetShortcut,
    LibraryStar,
)
from backend.modules.assets import AssetDescriptor, get_kind, model_for
from backend.modules.bookmarks import bookmark_statuses_for_refs
from backend.modules.library.paths import FolderIndex
from backend.modules.library.schemas import FolderKind, LibraryItem, ShortcutTarget
from backend.modules.library.transfers.capabilities import supported_transfers

TRASH_RETENTION = timedelta(days=30)


def days_remaining(trashed_at: datetime | None, now: datetime | None = None) -> int | None:
    if trashed_at is None:
        return None
    left = trashed_at + TRASH_RETENTION - (now or datetime.now(timezone.utc))
    return max(0, left.days + (1 if left.seconds else 0))


def folder_item(
    folder: AssetFolder,
    *,
    starred: bool,
    has_subfolders: bool,
    index: FolderIndex | None = None,
    trash_id: uuid.UUID | None = None,
) -> LibraryItem:
    return LibraryItem(
        item_type="folder",
        type="folder",
        id=folder.id,
        name=folder.name,
        created_at=folder.created_at,
        modified_at=folder.updated_at,
        starred=starred,
        restricted=folder.access_tuple_id is not None,
        folder_id=folder.parent_id,
        path=index.path_of(folder.parent_id) if index and folder.parent_id else None,
        folder_kind=cast(FolderKind, folder.kind),
        has_subfolders=has_subfolders,
        trashed_at=folder.trashed_at if folder.trash_root else None,
        trash_id=folder.trash_id if folder.trash_root else None,
        days_remaining=days_remaining(folder.trashed_at) if folder.trash_root else None,
        transfers=supported_transfers("folder"),
    )


def asset_item(
    descriptor: AssetDescriptor,
    *,
    starred: bool,
    placement: AssetFolderPlacement | None,
    index: FolderIndex | None = None,
) -> LibraryItem:
    return LibraryItem(
        item_type="asset",
        type=descriptor.kind.value,
        id=descriptor.id,
        name=descriptor.name,
        created_at=descriptor.created_at,
        modified_at=descriptor.updated_at,
        starred=starred,
        restricted=placement is not None and placement.access_tuple_id is not None,
        folder_id=placement.folder_id if placement else None,
        path=index.path_of(placement.folder_id) if index and placement else None,
        asset=descriptor,
        trashed_at=placement.trashed_at if placement and placement.trash_root else None,
        trash_id=placement.trash_id if placement and placement.trash_root else None,
        days_remaining=(
            days_remaining(placement.trashed_at) if placement and placement.trash_root else None
        ),
        transfers=supported_transfers(descriptor.kind.value),
    )


def annotate_assets(session: Session, project_id: uuid.UUID, items: list[LibraryItem]) -> None:
    """Fill each asset row's tags and note, two queries for the whole page."""
    from backend.modules.assets.workspace_enrichment import load_note_map, load_tag_map

    refs = [(item.asset.kind.value, item.asset.id) for item in items if item.asset is not None]
    tags = load_tag_map(session, project_id, refs)
    notes = load_note_map(session, project_id, refs)
    for item in items:
        if item.asset is not None:
            key = (item.asset.kind.value, item.asset.id)
            item.asset.tags = tags.get(key, [])
            item.note = notes.get(key)


def shortcut_item(
    shortcut: AssetShortcut,
    target: ShortcutTarget,
    *,
    starred: bool,
    index: FolderIndex | None = None,
    modified_at: datetime | None = None,
) -> LibraryItem:
    return LibraryItem(
        item_type="shortcut",
        type="shortcut",
        id=shortcut.id,
        name=shortcut.name_override or target.name,
        created_at=shortcut.created_at,
        modified_at=modified_at or shortcut.updated_at,
        starred=starred,
        restricted=shortcut.access_tuple_id is not None,
        folder_id=shortcut.folder_id,
        path=index.path_of(shortcut.folder_id) if index else None,
        shortcut=target,
        trashed_at=shortcut.trashed_at if shortcut.trash_root else None,
        trash_id=shortcut.trash_id if shortcut.trash_root else None,
        days_remaining=days_remaining(shortcut.trashed_at) if shortcut.trash_root else None,
        transfers=supported_transfers("shortcut"),
    )


def placements_for(
    session: Session, project_id: uuid.UUID, refs: Iterable[tuple[str, uuid.UUID]]
) -> dict[tuple[str, uuid.UUID], AssetFolderPlacement]:
    """The placement of each asset, keyed by the id the caller listed it under."""
    wanted = list(dict.fromkeys(refs))
    if not wanted:
        return {}
    logical = session.exec(
        select(AssetFolderPlacement).where(
            col(AssetFolderPlacement.project_id) == project_id,
            sa.tuple_(
                col(AssetFolderPlacement.asset_kind), col(AssetFolderPlacement.logical_asset_id)
            ).in_(wanted),
        )
    ).all()
    found = {(row.asset_kind, row.logical_asset_id): row for row in logical}
    missing = [ref for ref in wanted if ref not in found]
    if missing:
        # A branch copy is listed under its own id; its placement is the logical one.
        copies = session.execute(
            sa.text(
                "SELECT c.resource_kind, c.resource_id, c.logical_resource_id "
                "FROM project_branch_changes c WHERE c.project_id = :project "
                "AND c.resource_id <> c.logical_resource_id "
                "AND (c.resource_kind, c.resource_id) IN :refs"
            ).bindparams(sa.bindparam("refs", expanding=True)),
            {"project": project_id, "refs": [tuple(map(str, ref)) for ref in missing]},
        ).all()
        extra = placements_for(
            session, project_id, [(row.resource_kind, row.logical_resource_id) for row in copies]
        )
        for row in copies:
            placement = extra.get((row.resource_kind, row.logical_resource_id))
            if placement is not None:
                found[(row.resource_kind, row.resource_id)] = placement
    return found


def starred_refs(
    session: Session,
    *,
    project_id: uuid.UUID,
    user_id: uuid.UUID,
    assets: Sequence[tuple[str, uuid.UUID]],
    folders: Sequence[uuid.UUID],
    shortcuts: Sequence[uuid.UUID],
) -> set[tuple[str, uuid.UUID]]:
    """Which of the listed items the person starred."""
    starred: set[tuple[str, uuid.UUID]] = set()
    if assets:
        statuses = bookmark_statuses_for_refs(session, user_id=user_id, refs=list(assets))
        starred.update(ref for ref, on in statuses.items() if on)
    wanted = [("folder", folder) for folder in folders] + [
        ("shortcut", shortcut) for shortcut in shortcuts
    ]
    if wanted:
        rows = session.exec(
            select(LibraryStar.item_type, LibraryStar.item_id).where(
                col(LibraryStar.project_id) == project_id,
                col(LibraryStar.user_id) == user_id,
                sa.tuple_(col(LibraryStar.item_type), col(LibraryStar.item_id)).in_(wanted),
            )
        ).all()
        starred.update((kind, item_id) for kind, item_id in rows)
    return starred


def asset_names(
    session: Session, refs: Iterable[tuple[str, uuid.UUID]]
) -> dict[tuple[str, uuid.UUID], str]:
    """Names of the assets the caller can see, by kind and id."""
    by_kind: dict[str, set[uuid.UUID]] = {}
    for kind, asset_id in refs:
        by_kind.setdefault(kind, set()).add(asset_id)
    names: dict[tuple[str, uuid.UUID], str] = {}
    for kind, ids in by_kind.items():
        model = model_for(kind)
        name_column = getattr(model, get_kind(kind).name_column)
        id_column = getattr(model, "id")
        for asset_id, name in session.exec(
            select(id_column, name_column).where(id_column.in_(ids))
        ):
            names[(kind, asset_id)] = str(name)
    return names
