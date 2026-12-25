"""Which entity a stored reference to an entity should present, across projects.

Pins, bookmarks and glossary assignments may hold an entity id from before a
merge. ``fold_targets`` answers per project, so a reader holding ids from
several projects (a user's bookmarks, a term used across a tenant) groups
them by the project each entity belongs to and asks once per project.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Hashable, Iterable
from typing import Any, TypeVar

from sqlalchemy import select as sa_select
from sqlmodel import Session, col

from backend.models.knowledge.entities import Entity
from backend.modules.assets.types import AssetKind


def presented_entity_ids(
    session: Session, entity_ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, uuid.UUID]:
    """Each entity id mapped to the entity a reader should present for it.

    A merged-away entity maps to its survivor when it may fold onto it, else
    to itself. Ids the session cannot read are absent: callers keep them as
    they are.
    """
    # Imported here: the ontology package imports assets while it loads.
    from backend.modules.ontology.entity_survivors import fold_targets

    wanted = set(entity_ids)
    if not wanted:
        return {}
    project_of: dict[uuid.UUID, uuid.UUID] = {
        entity_id: project_id
        for entity_id, project_id in session.execute(
            sa_select(col(Entity.id), col(Entity.project_id)).where(col(Entity.id).in_(wanted))
        )
    }
    ids_by_project: dict[uuid.UUID, set[uuid.UUID]] = {}
    for entity_id, project_id in project_of.items():
        ids_by_project.setdefault(project_id, set()).add(entity_id)
    presented: dict[uuid.UUID, uuid.UUID] = {}
    for project_id, ids in ids_by_project.items():
        presented.update(fold_targets(session, project_id=project_id, entity_ids=ids))
    return presented


def answering_asset_ids(
    session: Session, *, asset_kind: AssetKind, asset_id: uuid.UUID
) -> list[uuid.UUID]:
    """The asset ids whose attachments a reader of this asset is shown.

    An entity answers for the duplicates merged into it that may fold onto
    it, so a writer removing what the reader showed acts on the same rows.
    Any other asset answers only for itself.
    """
    # Imported here: the ontology package imports assets while it loads.
    from backend.modules.ontology.entity_survivors import ids_answering_for

    if asset_kind is not AssetKind.ENTITY:
        return [asset_id]
    return ids_answering_for(session, entity_id=asset_id)


Row = TypeVar("Row", bound=Any)
Key = TypeVar("Key", bound=Hashable)


def shown_per_key(
    rows: Iterable[Row],
    answering: list[uuid.UUID],
    key: Callable[[Row], Key],
    *,
    asset_id: Callable[[Row], uuid.UUID] = lambda row: row.asset_id,
) -> dict[Key, Row]:
    """The row a reader is shown per ``key``: the first in answering order.

    ``answering`` comes from ``answering_asset_ids``, so the asset's own row
    wins and a merged duplicate's row fills a key the asset lacks.
    """

    rank = {answering_id: position for position, answering_id in enumerate(answering)}
    shown: dict[Key, Row] = {}
    for row in sorted(rows, key=lambda candidate: rank[asset_id(candidate)]):
        shown.setdefault(key(row), row)
    return shown


def require_member_writes(
    session: Session,
    *,
    project_id: uuid.UUID,
    asset_kind: AssetKind,
    asset_id: uuid.UUID,
    held_by: Iterable[uuid.UUID],
) -> None:
    """Refuse removing what a merged duplicate holds unless the caller may edit it.

    The caller's authority was checked on ``asset_id``. A duplicate that folds
    onto it shares its record requirement but may carry its own editor
    restriction, so each duplicate that holds a row being removed is checked
    too.
    """

    from backend.core.auth.asset_capability import require_assets_write

    members = sorted({held for held in held_by if held != asset_id}, key=str)
    if members:
        require_assets_write(
            session, project_id=project_id, asset_kind=asset_kind, asset_ids=members
        )


__all__ = [
    "answering_asset_ids",
    "presented_entity_ids",
    "require_member_writes",
    "shown_per_key",
]
