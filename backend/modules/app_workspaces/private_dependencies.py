"""Assets an app's source names that sit in the caller's own My files.

App code names the project assets it reads by id. An item in a person's My
files is private to that person, so everyone else who opens the app gets a
not-found error wherever the app reads it. Only the owner is told, matching
``lodge_library_item_owner``, and only the owner can move the item out. While the app
itself is private to its author, nobody else can open it and there is nothing to tell.
"""

from __future__ import annotations

import re
import uuid

from sqlmodel import Session, select

from backend.core.auth.base import AuthUser
from backend.models.workspaces.app import AppPrivateDependency, AppWorkspace, AppWorkspaceRead
from backend.models.workspaces.app_publications import PublicAppPublication
from backend.modules.app_workspaces.writeback import warnings_of, workspace_review
from backend.modules.assets import AssetKind
from backend.modules.library.items import asset_names
from backend.modules.library.my_files import items_in_my_files, person_id
from backend.modules.permissions.data_access.sharing import sharing_state

_UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")


def referenced_ids(source_files: dict[str, str]) -> list[str]:
    """Every UUID literal in the app source, lowercased and deduplicated."""
    found = {match.lower() for body in source_files.values() for match in _UUID.findall(body)}
    return sorted(found)


def _only_author_opens(
    session: Session, project_id: uuid.UUID, app_id: uuid.UUID, person: uuid.UUID
) -> bool:
    """The app sits in the author's My files, unpublished and shared with nobody else."""
    if not items_in_my_files(session, project_id, person, [app_id]):
        return False
    published = session.exec(
        select(PublicAppPublication.id).where(
            PublicAppPublication.app_workspace_id == app_id,
            PublicAppPublication.revoked_at.is_(None),  # type: ignore[union-attr]
        )
    ).first()
    if published is not None:
        return False
    state = sharing_state(session, project_id, AssetKind.APP_WORKSPACE.value, app_id, person)
    return bool(state["restricted"]) and all(
        recipient["principal_id"] == str(person) for recipient in state["recipients"]
    )


def private_dependencies(
    session: Session,
    workspace: AppWorkspace,
    addressed_id: uuid.UUID,
    user: AuthUser,
) -> list[AppPrivateDependency]:
    """The assets the app names that only the caller can open, from their My files."""
    person = person_id(user)
    if person is None:
        return []
    ids = [value for value in referenced_ids(workspace.source_files) if value != str(addressed_id)]
    refs = items_in_my_files(session, workspace.project_id, person, ids)
    if not refs or _only_author_opens(session, workspace.project_id, addressed_id, person):
        return []
    names = asset_names(session, refs)
    return [
        AppPrivateDependency(asset_kind=kind, asset_id=asset_id, name=names.get((kind, asset_id)))
        for kind, asset_id in refs
    ]


def workspace_read(
    session: Session,
    row: AppWorkspace,
    addressed_id: uuid.UUID,
    user: AuthUser,
    *,
    with_review: bool = True,
) -> AppWorkspaceRead:
    """The workspace as addressed (never a branch copy's own id), with its private dependencies.

    The writeback review resolves every field the app edits to its source, which can
    take seconds, so a caller that only runs the app leaves it out."""
    review = workspace_review(session, row, user) if with_review else None
    return AppWorkspaceRead.model_validate(row, from_attributes=True).model_copy(
        update={
            "id": addressed_id,
            "writeback_warnings": warnings_of(review),
            "writeback_review": review,
            "private_dependencies": private_dependencies(session, row, addressed_id, user),
        }
    )
