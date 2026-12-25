"""Place a template copy's assets in the same shared Library folders as the template."""

from __future__ import annotations

import uuid
from collections import defaultdict

from sqlalchemy import text
from sqlmodel import Session

from backend.core.auth.confined_user import project_user_principal
from backend.core.auth.database_principal import database_principal
from backend.core.middleware.principal_context import principal_scope
from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.modules.library.operations import (
    ItemRef,
    ensure_paths,
    move_items,
    wait_for_project_library,
)
from backend.modules.projects.definition_copy.errors import DefinitionCopyError
from backend.modules.projects.definition_copy.ids import IdMap


def place_in_template_folders(
    session: Session,
    *,
    folder_paths: dict[uuid.UUID, tuple[str, tuple[str, ...]]],
    ids: IdMap,
    target: Project,
    actor_id: uuid.UUID | None,
) -> int:
    """Recreate the template's folders and move each copied asset into its folder.

    An asset the copy did not create (a pipeline output, a record a pipeline
    makes) has no copy to place. Returns how many assets were placed.

    The database accepts a Library change only from the transaction's own
    principal under a signed authorization, so the folders are made and
    filled as ``actor_id``, the copy's owner, confined to the copied project.
    """
    by_path: dict[str, list[ItemRef]] = defaultdict(list)
    for template_id, (asset_kind, segments) in folder_paths.items():
        copy_id = ids.created.get(template_id)
        if copy_id is None:
            continue
        by_path["/".join(segments)].append(ItemRef(asset_kind, copy_id))
    if not by_path:
        return 0
    user = session.get(User, actor_id) if actor_id is not None else None
    if user is None:
        raise DefinitionCopyError(
            "The template keeps files in folders, and folders are created by a person. "
            "The copy has no owner to create them as."
        )
    actor = project_user_principal(user, target)
    place_new_assets_now(session)
    # A template copy waits out a running data load instead of failing busy.
    wait_for_project_library(session, target.id)
    placed = 0
    with principal_scope(database_principal(actor)):
        folders = ensure_paths(session, target.id, None, sorted(by_path), actor=actor)
        for path, items in sorted(by_path.items()):
            move_items(session, target.id, items, folders[path], actor=actor)
            placed += len(items)
    return placed


def place_new_assets_now(session: Session) -> None:
    """Give every asset this transaction created its Library placement now.

    The placement trigger is deferred to commit, so an asset created in this
    transaction has nothing to move yet. Firing it here places each new asset
    exactly where commit would (the project root, since system work names no
    folder), and later inserts go back to placing at commit.
    """
    session.execute(text("SET CONSTRAINTS lodge_place_new_asset IMMEDIATE"))
    session.execute(text("SET CONSTRAINTS lodge_place_new_asset DEFERRED"))


__all__ = ["place_in_template_folders", "place_new_assets_now"]
