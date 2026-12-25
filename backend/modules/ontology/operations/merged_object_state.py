"""Operational state that follows a merge.

A merge is a revision membership: the merged-away entity keeps its
``ontology_object_states`` row and the survivor shows the merged entity's
facts. This module answers "which state row is this entity in" so a survivor
is never reported as stateless, and never re-enters its initial state, only
because its state was recorded under a member.

The rule, one place for every reader and writer:

- The entity's own row wins. A survivor that has been in the machine keeps
  its own state whatever its members say.
- Inside a branch, a working copy with no row of its own is in the state of
  the Main entity it was forked from: copy-on-write changed its id, not its
  state.
- Otherwise the survivor inherits the state of a foldable member (the access
  rule is ``foldable_members_of``'s: a member qualifies only when it has no
  record requirement of its own or the survivor's exact one, so a restricted
  member's state never reaches an open survivor). When several members hold
  a row, the most recently updated one wins, ties broken by the later
  ``state_entered_at`` and then the larger id, so the choice is deterministic.

Stored rows are never rewritten here. A writer that must transition the
survivor seeds the survivor's own row from the inherited one
(``ensure_object_state``), which is the point the survivor takes the state
over.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import OntologyObjectState
from backend.modules.ontology.active_revision_access import active_entity_graph_revision_id
from backend.modules.ontology.entity_survivors import fold_targets, foldable_members_of
from backend.modules.ontology.identity_resolution.revisions.revision_sql import (
    effective_revision_membership_cte,
)
from backend.modules.ontology.operations.query_filters import tenant_filter
from backend.modules.project_branches.copy_on_write import branch_entity_forks, entity_fork_origins

#: ``state_context`` key on a survivor row seeded from a member's state: the
#: member entity whose state the survivor took over.
INHERITED_FROM_KEY = "inherited_from_entity_id"

#: Narrows a state-row select to the rows a caller reads (for example the
#: checked-out branch's scope clause). ``None`` keeps the ORM's own scoping.
RowScope = Callable[[Any], Any]


def state_owner(session: Session, entity: Entity) -> Entity:
    """The entity whose state row answers for ``entity``.

    A merged-away entity that may fold onto its survivor has no state of its
    own any more: a stale reference to it (a run or reservation recorded
    before the merge) reads and moves the survivor's state. Every other entity
    owns its state.
    """
    owner_id = fold_targets(session, project_id=entity.project_id, entity_ids=[entity.id])[
        entity.id
    ]
    if owner_id == entity.id:
        return entity
    return session.get(Entity, owner_id) or entity


def pick_inherited_state(rows: Sequence[OntologyObjectState]) -> OntologyObjectState:
    """The member state a survivor inherits: the most recently updated row."""
    return max(rows, key=lambda row: (row.updated_at, row.state_entered_at, str(row.id)))


def _state_rows(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    entity_ids: Iterable[uuid.UUID],
    row_scope: RowScope | None,
) -> list[OntologyObjectState]:
    ids = list(dict.fromkeys(entity_ids))
    if not ids:
        return []
    stmt = select(OntologyObjectState).where(col(OntologyObjectState.entity_id).in_(ids))
    stmt = tenant_filter(stmt, OntologyObjectState, tenant_id)
    if row_scope is not None:
        stmt = row_scope(stmt)
    return list(session.exec(stmt).all())


@dataclass(frozen=True)
class ResolvedStateRows:
    """``effective_state_rows`` plus where each answering row came from.

    ``fork_origins`` maps each resolved branch working copy that has no row of
    its own to the Main entity it was forked from; a row in ``rows`` whose
    ``entity_id`` is that origin carries the origin's state forward, any
    other foreign row was inherited from a merged member.
    """

    rows: dict[uuid.UUID, OntologyObjectState]
    fork_origins: dict[uuid.UUID, uuid.UUID]


def resolve_state_rows(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    entity_ids: Iterable[uuid.UUID],
    row_scope: RowScope | None = None,
    foldable_members: Mapping[uuid.UUID, list[uuid.UUID]] | None = None,
) -> ResolvedStateRows:
    """The state row each entity is in: its own, its fork origin's, or a member's.

    Precedence: the entity's own row; for a branch working copy, the row of
    the Main entity it was forked from (copy-on-write gave the copy a new id,
    while Main's row stays keyed on the Main id); then a merged member's,
    first the entity's own members, then its fork origin's. Entities in no
    state are absent.
    """
    ids = list(dict.fromkeys(entity_ids))
    own = {
        row.entity_id: row
        for row in _state_rows(session, tenant_id=tenant_id, entity_ids=ids, row_scope=row_scope)
    }
    stateless = [entity_id for entity_id in ids if entity_id not in own]
    if not stateless:
        return ResolvedStateRows(rows=own, fork_origins={})
    origins = entity_fork_origins(session, project_id=project_id, entity_ids=stateless)
    origin_rows = {
        row.entity_id: row
        for row in _state_rows(
            session, tenant_id=tenant_id, entity_ids=origins.values(), row_scope=row_scope
        )
    }
    effective = dict(own)
    effective.update(
        {
            working: origin_rows[origin]
            for working, origin in origins.items()
            if origin in origin_rows
        }
    )
    stateless = [entity_id for entity_id in stateless if entity_id not in effective]
    canonical_ids = {
        entity_id: [entity_id, *([origins[entity_id]] if entity_id in origins else [])]
        for entity_id in stateless
    }
    members = (
        foldable_members
        if foldable_members is not None and not origins
        else foldable_members_of(
            session,
            canonical_ids=[canonical for ids_ in canonical_ids.values() for canonical in ids_],
        )
    )
    member_rows: dict[uuid.UUID, list[OntologyObjectState]] = {}
    for row in _state_rows(
        session,
        tenant_id=tenant_id,
        entity_ids=[member for ids_ in members.values() for member in ids_],
        row_scope=row_scope,
    ):
        member_rows.setdefault(row.entity_id, []).append(row)
    for entity_id, canonicals in canonical_ids.items():
        for canonical in canonicals:
            candidates = [
                row for member in members.get(canonical, ()) for row in member_rows.get(member, [])
            ]
            if candidates:
                effective[entity_id] = pick_inherited_state(candidates)
                break
    return ResolvedStateRows(
        rows=effective,
        fork_origins={
            working: origin for working, origin in origins.items() if working in effective
        },
    )


def effective_state_rows(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    entity_ids: Iterable[uuid.UUID],
    row_scope: RowScope | None = None,
    foldable_members: Mapping[uuid.UUID, list[uuid.UUID]] | None = None,
) -> dict[uuid.UUID, OntologyObjectState]:
    """The state row each entity is in (see ``resolve_state_rows``).

    A returned row whose ``entity_id`` is not the key came from the entity's
    fork origin or a merged member.
    """
    return resolve_state_rows(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        entity_ids=entity_ids,
        row_scope=row_scope,
        foldable_members=foldable_members,
    ).rows


def inherited_state_rows(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    entity_ids: Iterable[uuid.UUID],
    row_scope: RowScope | None = None,
) -> dict[uuid.UUID, OntologyObjectState]:
    """Only the entities that inherit: rows held by a fork origin or a member."""
    effective = effective_state_rows(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        entity_ids=entity_ids,
        row_scope=row_scope,
    )
    return {entity_id: row for entity_id, row in effective.items() if row.entity_id != entity_id}


def inherited_state_index(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    row_scope: RowScope | None = None,
) -> dict[uuid.UUID, OntologyObjectState]:
    """Every entity in the project that inherits a state it holds no row for.

    For sweeps and filters that cannot start from a known id list. Two kinds
    inherit: a survivor whose merged member has a row, and, inside a branch,
    a working copy whose Main origin is in a state (its own row, or one its
    origin inherits). Entities with a row of their own are absent (their own
    row wins); each value is the row the entity inherits. Bounded by the
    merged entities that have a state row plus the branch's own forks, not by
    the project's entity count.
    """
    inherited = _survivor_state_index(
        session, project_id=project_id, tenant_id=tenant_id, row_scope=row_scope
    )
    branch_id = current_project_branch_id()
    if branch_id is None:
        return inherited
    forks = branch_entity_forks(session, branch_id=branch_id, project_id=project_id)
    if not forks:
        return inherited
    stated = {
        row.entity_id: row
        for row in _state_rows(
            session,
            tenant_id=tenant_id,
            entity_ids=[*forks, *forks.values()],
            row_scope=row_scope,
        )
    }
    for working, origin in forks.items():
        if working in stated:
            continue
        origin_row = stated.get(origin) or inherited.get(origin)
        if origin_row is not None:
            inherited[working] = origin_row
    return inherited


def _survivor_state_index(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    row_scope: RowScope | None,
) -> dict[uuid.UUID, OntologyObjectState]:
    """Every survivor in the project that inherits a merged member's state."""
    revision_id = active_entity_graph_revision_id(session, project_id=project_id)
    if revision_id is None:
        return {}
    membership = effective_revision_membership_cte(include_self_overrides=False, materialized=True)
    stateful_pairs = session.execute(
        text(
            f"""WITH RECURSIVE {membership}
            SELECT DISTINCT member.member_entity_id, member.canonical_entity_id
            FROM effective_revision_memberships member
            WHERE EXISTS (
                SELECT 1 FROM ontology_object_states state_row
                WHERE state_row.entity_id = member.member_entity_id
                  AND state_row.project_id = :project_id
            )"""
        ),
        {"active_revision_id": revision_id, "project_id": project_id},
    ).all()
    if not stateful_pairs:
        return {}
    # The same access rule as every other fold: only members a survivor may
    # show, so a restricted member's state never reaches an open survivor.
    foldable = foldable_members_of(
        session, canonical_ids={survivor for _member, survivor in stateful_pairs}
    )
    folded = {
        member: survivor
        for member, survivor in stateful_pairs
        if member in foldable.get(survivor, ())
    }
    if not folded:
        return {}
    by_survivor: dict[uuid.UUID, list[OntologyObjectState]] = {}
    for row in _state_rows(session, tenant_id=tenant_id, entity_ids=folded, row_scope=row_scope):
        by_survivor.setdefault(folded[row.entity_id], []).append(row)
    has_own = {
        row.entity_id
        for row in _state_rows(
            session, tenant_id=tenant_id, entity_ids=by_survivor, row_scope=row_scope
        )
    }
    return {
        survivor: pick_inherited_state(rows)
        for survivor, rows in by_survivor.items()
        if survivor not in has_own
    }


__all__ = [
    "INHERITED_FROM_KEY",
    "ResolvedStateRows",
    "RowScope",
    "effective_state_rows",
    "inherited_state_index",
    "inherited_state_rows",
    "pick_inherited_state",
    "resolve_state_rows",
    "state_owner",
]
