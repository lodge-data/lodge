"""Folder paths for breadcrumbs and search results, from folders the caller can see."""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from typing import cast

from sqlalchemy import text
from sqlmodel import Session

from backend.modules.library.schemas import FolderKind, FolderPath, PathSegment


@dataclass(frozen=True)
class IndexedFolder:
    id: uuid.UUID
    parent_id: uuid.UUID | None
    name: str
    kind: FolderKind = "folder"


class FolderIndex:
    """The visible ancestors needed by one page, loaded in one bounded query.

    Row-level security decides which folders appear, so an ancestor the caller
    cannot see is simply absent and a path stops below it.
    """

    def __init__(self, folders: list[IndexedFolder]) -> None:
        self._folders = {folder.id: folder for folder in folders}

    @classmethod
    def load(
        cls, session: Session, project_id: uuid.UUID, folder_ids: Iterable[uuid.UUID]
    ) -> "FolderIndex":
        wanted = list(set(folder_ids))
        if not wanted:
            return cls([])
        rows = session.execute(
            text("""
            WITH RECURSIVE paths AS (
                SELECT id, parent_id, name, kind FROM asset_folders
                WHERE project_id=:project AND id=ANY(CAST(:folders AS uuid[])) AND purged_at IS NULL
                UNION
                SELECT f.id, f.parent_id, f.name, f.kind FROM asset_folders f
                JOIN paths p ON f.id=p.parent_id
                WHERE f.project_id=:project AND f.purged_at IS NULL AND p.kind <> 'personal'
            ) SELECT id, parent_id, name, kind FROM paths
        """),
            {"project": project_id, "folders": wanted},
        )
        return cls(
            [
                IndexedFolder(row.id, row.parent_id, row.name, cast(FolderKind, row.kind))
                for row in rows
            ]
        )

    def path_of(self, folder_id: uuid.UUID | None) -> FolderPath:
        segments: list[PathSegment] = []
        truncated = False
        seen: set[uuid.UUID] = set()
        current = folder_id
        while current is not None and current not in seen:
            seen.add(current)
            folder = self._folders.get(current)
            if folder is None:
                truncated = bool(segments)
                break
            segments.append(PathSegment(id=folder.id, name=folder.name, kind=folder.kind))
            # A path inside My files starts at My files, as the rail shows it.
            current = None if folder.kind == "personal" else folder.parent_id
        segments.reverse()
        return FolderPath(segments=segments, truncated=truncated)
