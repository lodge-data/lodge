"""My files and Shared with me: each person's own corner of a shared project Library.

Items in My files are private to their owner through canonical asset sharing,
so the folder rules live in Postgres (migration 0749). This module answers the
two per-person questions the browser asks: what others have shared with me, and
how many items a move would take out of my private space.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from pydantic import BaseModel
from sqlalchemy import text
from sqlmodel import Session

from backend.core.auth.base import AuthUser
from backend.modules.library.operations import FOLDER, ItemRef
from backend.modules.library.schemas import LibraryItem
from backend.modules.library.views import ViewRequest, _hydrate


def list_shared_with_me(session: Session, request: ViewRequest) -> tuple[list[LibraryItem], bool]:
    """Items shared with the caller or their groups and roles, newest share first.

    The database returns references only; each item is read through the policed
    asset tables, so anything the caller cannot open is dropped here.
    """
    assert request.user_id is not None
    rows = session.execute(
        text(
            "SELECT asset_kind, asset_id, shared_at, owner_id, owner_name FROM "
            "lodge_library_shared_with_me(:project, :limit, :offset)"
        ),
        {"project": request.project_id, "limit": request.limit + 1, "offset": request.offset},
    ).all()
    shared = {(row.asset_kind, row.asset_id): row for row in rows[: request.limit]}
    items = _hydrate(
        session,
        request,
        [("asset", kind, asset_id) for kind, asset_id in shared],
    )
    result = [
        item.model_copy(
            update={
                "shared_at": shared[(item.type, item.id)].shared_at,
                "owner_id": shared[(item.type, item.id)].owner_id,
                "owner_name": shared[(item.type, item.id)].owner_name,
            }
        )
        for item in items
    ]
    return result, len(rows) > request.limit


class AppTestVersion(BaseModel):
    """An app as it stands on one of the caller's own open branches."""

    app_id: uuid.UUID
    name: str
    branch_id: uuid.UUID
    branch_name: str
    updated_at: datetime


def my_app_versions(
    session: Session, project_id: uuid.UUID, person: uuid.UUID
) -> list[AppTestVersion]:
    """The apps changed on branches the person created and has not merged or closed.

    A branch holds its own copy of an app only once the app is changed there, so
    a branch made for other work lists nothing. Each version carries the app's
    own id, which is what its link opens. Archived apps are left out.
    """
    rows = session.execute(
        text(
            "SELECT DISTINCT ON (a.id) c.logical_resource_id AS app_id, a.name, "
            "b.id AS branch_id, b.name AS branch_name, a.updated_at "
            "FROM project_branches b "
            "JOIN project_branch_changes c ON c.branch_id = b.id "
            "AND c.resource_kind = 'app_workspace' "
            "JOIN app_workspaces a ON a.id = c.resource_id AND a.project_branch_id = b.id "
            "WHERE b.project_id = :project AND b.created_by = :person "
            "AND b.status = 'active' AND a.archived_at IS NULL ORDER BY a.id"
        ),
        {"project": project_id, "person": person},
    ).mappings()
    versions = [AppTestVersion.model_validate(dict(row)) for row in rows]
    return sorted(versions, key=lambda version: version.updated_at, reverse=True)


@dataclass(frozen=True)
class MyFilesCrossing:
    """Items a move takes out of, or brings into, the caller's My files."""

    leaving: int
    entering: int


_CROSSING_SQL = """
WITH RECURSIVE moved(id) AS (
    SELECT f.id FROM asset_folders f WHERE f.id = ANY(:folders)
    UNION ALL
    SELECT f.id FROM asset_folders f JOIN moved m ON f.parent_id = m.id
), items AS (
    SELECT f.owner_user_id FROM asset_folder_placements p
    JOIN asset_folders f ON f.id = p.folder_id
    JOIN jsonb_to_recordset(CAST(:assets AS jsonb)) AS a(type text, id uuid)
      ON p.asset_kind = a.type AND p.logical_asset_id = a.id
    WHERE p.project_id = :project AND p.trashed_at IS NULL AND p.purged_at IS NULL
    UNION ALL
    SELECT f.owner_user_id FROM asset_folder_placements p
    JOIN asset_folders f ON f.id = p.folder_id
    WHERE p.project_id = :project AND p.trashed_at IS NULL AND p.purged_at IS NULL
      AND p.folder_id IN (SELECT id FROM moved)
), destination AS (
    SELECT owner_user_id FROM asset_folders WHERE id = :destination
)
SELECT
    count(*) FILTER (WHERE i.owner_user_id = :person
                     AND d.owner_user_id IS DISTINCT FROM :person),
    count(*) FILTER (WHERE i.owner_user_id IS DISTINCT FROM :person
                     AND d.owner_user_id = :person)
FROM items i CROSS JOIN destination d
"""


def my_files_crossing(
    session: Session,
    project_id: uuid.UUID,
    person_id: uuid.UUID | None,
    items: Sequence[ItemRef],
    destination_id: uuid.UUID,
) -> MyFilesCrossing:
    """Count the items a move takes across the boundary of the caller's My files."""
    if person_id is None:
        return MyFilesCrossing(0, 0)
    leaving, entering = session.execute(
        text(_CROSSING_SQL),
        {
            "project": project_id,
            "person": person_id,
            "destination": destination_id,
            "folders": [item.id for item in items if item.type == FOLDER],
            "assets": _asset_json(items),
        },
    ).one()
    return MyFilesCrossing(int(leaving), int(entering))


def _asset_json(items: Sequence[ItemRef]) -> str:
    return json.dumps([item.as_json() for item in items if item.type not in (FOLDER, "shortcut")])


def person_id(user: AuthUser) -> uuid.UUID | None:
    """The person whose My files a caller owns; service principals own none."""
    if getattr(user, "principal_kind", "user") != "user":
        return None
    try:
        return uuid.UUID(str(user.user_id))
    except (TypeError, ValueError):
        return None


# Driven from the owner's folders (ix_asset_folders_owner, then the placements'
# folder index): My files subfolders inherit owner_user_id from My files itself.
_IN_MY_FILES_SQL = """
SELECT p.asset_kind, p.logical_asset_id
FROM asset_folders f
JOIN asset_folder_placements p ON p.folder_id = f.id
WHERE f.owner_user_id = :person AND f.project_id = :project
  AND p.project_id = :project
  AND p.logical_asset_id = ANY(CAST(:ids AS uuid[]))
  AND p.trashed_at IS NULL AND p.purged_at IS NULL
ORDER BY p.asset_kind, p.logical_asset_id
"""


def items_in_my_files(
    session: Session, project_id: uuid.UUID, person: uuid.UUID, ids: Sequence[uuid.UUID | str]
) -> list[tuple[str, uuid.UUID]]:
    """Which of ``ids`` sit anywhere in ``person``'s My files, as (kind, id)."""
    if not ids:
        return []
    rows = session.execute(
        text(_IN_MY_FILES_SQL),
        {"project": project_id, "person": person, "ids": [str(value) for value in ids]},
    ).all()
    return [(row.asset_kind, row.logical_asset_id) for row in rows]
