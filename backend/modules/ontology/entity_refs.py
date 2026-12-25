"""Resolve an entity id to the entity, its survivor, or its tombstone (G1).

Every entity id Lodge has issued answers one of three ways:

* ``Live``: the id names an entity the caller can read.
* ``Redirect``: the entity was merged away. ``survivor_id`` is the entity that
  answers for it in the active revision, found by
  ``entity_survivors.survivor_ids`` (the one membership walk).
* ``Deleted``: the row was hard-deleted. ``reason`` says why and
  ``successor_id`` names the entity that took over, when one did.

``NotFound`` is the fourth answer, for an id that names nothing the caller may
learn about. Row-level security hides an unreadable entity exactly as it hides
a missing one, so a hidden entity is never told apart from an absent id: the
membership walk is consulted only for an id with a visible row or a tombstone,
and a tombstone is served only to a caller who could have read the entity (the
table's read policy tests the record requirement it snapshotted) and only in
the branch that owned it.

The resolver reports ids, not access. It does not check operation restrictions
(``embed`` for a public reader, per-record holds) or whether the survivor or
successor is readable. ``api/ontology/entity_ref_reads.py`` applies those
before it returns anything built from a ref.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import or_
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ontology.branch_visibility import owned_by_clause
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_tombstones import EntityTombstone
from backend.models.project_branches import ProjectBranchChange
from backend.modules.ontology.entity_survivors import survivor_ids
from backend.modules.project_branches.copy_on_write import entity_fork_origins


@dataclass(frozen=True)
class Live:
    #: The row that answers: the id asked for, or the branch's working copy of it.
    entity_id: uuid.UUID


@dataclass(frozen=True)
class Deleted:
    reason: str
    successor_id: uuid.UUID | None
    deleted_at: datetime
    project_id: uuid.UUID


@dataclass(frozen=True)
class Redirect:
    survivor_id: uuid.UUID
    #: The requested id's own tombstone when its row is gone (the redirect then
    #: rests on the tombstone being readable), else None.
    deleted: Deleted | None = None


@dataclass(frozen=True)
class NotFound:
    pass


EntityRef = Live | Redirect | Deleted | NotFound

#: The visible row for a requested id, and whether that row is archived.
_VisibleRow = tuple[uuid.UUID, bool]


def _live_ids(
    session: Session, *, project_id: uuid.UUID, entity_ids: list[uuid.UUID]
) -> dict[uuid.UUID, _VisibleRow]:
    """The visible row id for each requested id that has one, with its archived flag.

    On a branch, the id of a Main entity the branch forked names the branch's
    working copy, and a Main entity the branch deleted names nothing. A branch
    working copy's id that names no visible row names the entity it was forked
    from, read in the selected scope: Main's row, or this branch's own copy.
    """

    rows = _visible_row_ids(session, project_id=project_id, entity_ids=entity_ids)
    unanswered = [entity_id for entity_id in entity_ids if entity_id not in rows]
    forked_from = entity_fork_origins(session, project_id=project_id, entity_ids=unanswered)
    if forked_from:
        found = _visible_row_ids(
            session, project_id=project_id, entity_ids=list(set(forked_from.values()))
        )
        rows.update(
            {copy: found[logical] for copy, logical in forked_from.items() if logical in found}
        )
    return rows


def _visible_row_ids(
    session: Session, *, project_id: uuid.UUID, entity_ids: list[uuid.UUID]
) -> dict[uuid.UUID, _VisibleRow]:
    """The row the selected scope shows for each id, by the id itself or its working copy."""

    scope = current_project_branch_id()
    rows: dict[uuid.UUID, _VisibleRow] = {}
    answered: set[uuid.UUID] = set()
    if scope is not None:
        working = dict(
            session.exec(
                select(
                    col(ProjectBranchChange.logical_resource_id),
                    col(ProjectBranchChange.resource_id),
                )
                .where(
                    ProjectBranchChange.branch_id == scope,
                    ProjectBranchChange.resource_kind == "entity",
                    col(ProjectBranchChange.logical_resource_id).in_(entity_ids),
                )
                .execution_options(include_all_project_branches=True)
            ).all()
        )
        answered = set(working)
        if working:
            copies = {
                copy: archived_at is not None
                for copy, archived_at in session.exec(
                    select(col(Entity.id), col(Entity.archived_at))
                    .where(
                        col(Entity.id).in_(list(working.values())),
                        Entity.project_id == project_id,
                        owned_by_clause(Entity, scope),
                    )
                    .execution_options(include_all_project_branches=True)
                ).all()
            }
            rows.update(
                {
                    logical: (copy, copies[copy])
                    for logical, copy in working.items()
                    if copy in copies
                }
            )
    remaining = [entity_id for entity_id in entity_ids if entity_id not in answered]
    if remaining:
        rows.update(
            {
                found: (found, archived_at is not None)
                for found, archived_at in session.exec(
                    select(col(Entity.id), col(Entity.archived_at)).where(
                        col(Entity.id).in_(remaining), Entity.project_id == project_id
                    )
                ).all()
            }
        )
    return rows


def _retired_with_tombstone(session: Session, archived_row_ids: list[uuid.UUID]) -> set[uuid.UUID]:
    """Archived rows that carry a tombstone: removed while other projects link to them."""

    if not archived_row_ids:
        return set()
    return set(
        session.exec(
            select(col(EntityTombstone.entity_id)).where(
                col(EntityTombstone.entity_id).in_(archived_row_ids)
            )
        ).all()
    )


def _deleted(
    session: Session, *, project_id: uuid.UUID, entity_ids: list[uuid.UUID]
) -> dict[uuid.UUID, Deleted]:
    scope = current_project_branch_id()
    tombstones = session.exec(
        select(EntityTombstone).where(
            col(EntityTombstone.entity_id).in_(entity_ids),
            EntityTombstone.project_id == project_id,
            or_(
                col(EntityTombstone.owning_branch_id).is_(None),
                col(EntityTombstone.owning_branch_id) == scope,
            ),
        )
    ).all()
    return {
        tombstone.entity_id: Deleted(
            tombstone.reason, tombstone.successor_id, tombstone.created_at, tombstone.project_id
        )
        for tombstone in tombstones
    }


def resolve_entity_refs(
    session: Session, *, project_id: uuid.UUID, entity_ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, EntityRef]:
    """Resolve many ids with a fixed number of queries, keyed by requested id."""

    ids = list(dict.fromkeys(entity_ids))
    if not ids:
        return {}
    visible = _live_ids(session, project_id=project_id, entity_ids=ids)
    # An entity removed while other projects link to it keeps its archived row and
    # gains a tombstone; it answers as deleted, not as an archived live entity.
    retired = _retired_with_tombstone(
        session, [row for row, archived in visible.values() if archived]
    )
    live = {requested: row for requested, (row, _) in visible.items() if row not in retired}
    gone = [entity_id for entity_id in ids if entity_id not in live]
    deleted = _deleted(session, project_id=project_id, entity_ids=gone) if gone else {}
    # Membership is consulted only for ids that answer: a visible row, or a
    # tombstone proving the row existed and is gone.
    answering = [entity_id for entity_id in ids if entity_id in live or entity_id in deleted]
    survivors = survivor_ids(session, project_id=project_id, entity_ids=answering)
    resolved: dict[uuid.UUID, EntityRef] = {}
    for entity_id in ids:
        survivor = survivors.get(entity_id, entity_id)
        if entity_id in answering and survivor != entity_id:
            resolved[entity_id] = Redirect(survivor, deleted.get(entity_id))
        elif entity_id in live:
            resolved[entity_id] = Live(live[entity_id])
        elif entity_id in deleted:
            resolved[entity_id] = deleted[entity_id]
        else:
            resolved[entity_id] = NotFound()
    return resolved


def resolve_entity_ref(
    session: Session, *, project_id: uuid.UUID, entity_id: uuid.UUID
) -> EntityRef:
    """Resolve one id: ``Live``, ``Redirect``, ``Deleted`` or ``NotFound``."""

    return resolve_entity_refs(session, project_id=project_id, entity_ids=[entity_id])[entity_id]


def owning_project_id(session: Session, entity_id: uuid.UUID) -> uuid.UUID | None:
    """The project an id belongs to, for reads that did not name one.

    Found from the entity's row or its tombstone, both under the caller's row
    security, so an id the caller cannot see has no project.
    """

    # The owner of an id does not depend on the selected branch: a Main row the
    # branch forked, or another branch's working copy, still belongs to its project.
    row = session.exec(
        select(col(Entity.project_id))
        .where(Entity.id == entity_id)
        .execution_options(include_all_project_branches=True)
    ).first()
    if row is not None:
        return row
    return session.exec(
        select(col(EntityTombstone.project_id)).where(EntityTombstone.entity_id == entity_id)
    ).first()


def is_off_scope(session: Session, *, project_id: uuid.UUID, entity_id: uuid.UUID) -> bool:
    """Whether the id names an entity of the project that the selected scope does not show.

    True for an entity created on another branch, and for one the selected
    branch deleted. Row-level security still hides an unreadable row, so this
    tells nothing about an entity the caller could not read anyway.
    """

    if _live_ids(session, project_id=project_id, entity_ids=[entity_id]):
        return False
    row = session.exec(
        select(col(Entity.id))
        .where(Entity.id == entity_id, Entity.project_id == project_id)
        .execution_options(include_all_project_branches=True)
    ).first()
    return row is not None


__all__ = [
    "Deleted",
    "EntityRef",
    "Live",
    "NotFound",
    "Redirect",
    "is_off_scope",
    "owning_project_id",
    "resolve_entity_ref",
    "resolve_entity_refs",
]
