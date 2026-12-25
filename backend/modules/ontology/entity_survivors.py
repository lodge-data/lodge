"""Where an entity id ended up: itself, or the survivor it was merged into.

Every merge is a revision membership: the merged-away row stays (archived on
Main, hidden by membership on a branch) and the active revision maps it to
its survivor. Any code that holds an entity id from before a merge (a claim,
a contribution, a source row's prior target, a link stored elsewhere) asks
here which entity answers for it now, so a merge never strands a fact on a
row nobody reads.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Sequence

from sqlalchemy import TextualSelect, bindparam, text
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlmodel import Session

from backend.modules.ontology.active_revision_access import active_entity_graph_revision_id
from backend.modules.ontology.identity_resolution.revisions.revision_sql import (
    effective_revision_membership_cte,
)

# The persisted effective set is flattened per revision, so one hop is the
# norm. A chain still open after this many hops is a cycle or corruption.
MAX_MERGE_HOPS = 8


class MergeChainError(RuntimeError):
    """A merge chain did not close within ``MAX_MERGE_HOPS`` hops."""


def merged_into(
    session: Session,
    *,
    revision_id: uuid.UUID,
    member_ids: Sequence[uuid.UUID],
) -> dict[uuid.UUID, uuid.UUID]:
    """Member -> survivor for the ids the revision merges away (one hop).

    Ids that are their own survivor, or that no merge touched, are absent.
    """

    if not member_ids:
        return {}
    membership = effective_revision_membership_cte(
        include_self_overrides=False,
        inline=True,
        output_member_entity_ids_param="entity_ids",
    )
    rows = session.execute(
        text(
            f"""WITH RECURSIVE {membership}
            SELECT member_entity_id, canonical_entity_id
            FROM effective_revision_memberships
            WHERE canonical_entity_id != member_entity_id"""
        ),
        {"active_revision_id": revision_id, "entity_ids": list(member_ids)},
    ).all()
    return {member: canonical for member, canonical in rows}


def merged_member_ids(revision_id: uuid.UUID) -> TextualSelect:
    """Every entity the revision merges into another, as one composable subquery.

    The same effective set ``merged_into`` reads, for SQL that filters or
    counts by it without loading the ids.
    """

    membership = effective_revision_membership_cte(include_self_overrides=False)
    return (
        text(
            f"WITH RECURSIVE {membership} "
            "SELECT member_entity_id FROM effective_revision_memberships"
        )
        .bindparams(bindparam("active_revision_id", revision_id, type_=PGUUID(as_uuid=True)))
        .columns(member_entity_id=PGUUID(as_uuid=True))
    )


def survivor_ids(
    session: Session,
    *,
    project_id: uuid.UUID,
    entity_ids: Iterable[uuid.UUID],
    revision_id: uuid.UUID | None = None,
) -> dict[uuid.UUID, uuid.UUID]:
    """Each id mapped to the entity that answers for it in the revision.

    ``revision_id`` defaults to the active revision of the selected scope
    (the checked-out branch's, else Main's). An id no merge touched maps to
    itself. Raises ``MergeChainError`` rather than return a stale survivor.
    """

    survivor = {entity_id: entity_id for entity_id in entity_ids}
    if not survivor:
        return survivor
    if revision_id is None:
        revision_id = active_entity_graph_revision_id(session, project_id=project_id)
    if revision_id is None:
        return survivor
    # Each hop asks only about the survivors the previous hop produced.
    frontier = set(survivor.values())
    for _ in range(MAX_MERGE_HOPS):
        merged = merged_into(session, revision_id=revision_id, member_ids=sorted(frontier, key=str))
        if not merged:
            return survivor
        survivor = {entity: merged.get(current, current) for entity, current in survivor.items()}
        frontier = set(merged.values())
    raise MergeChainError(
        f"merge chain in revision {revision_id} did not close within {MAX_MERGE_HOPS} hops"
    )


def members_of(
    session: Session,
    *,
    project_id: uuid.UUID,
    canonical_ids: Iterable[uuid.UUID],
    revision_id: uuid.UUID | None = None,
) -> dict[uuid.UUID, list[uuid.UUID]]:
    """The entities merged into each requested id, ordered by id.

    Membership is indexed by canonical, but the effective merge is defined
    per member (its latest delta wins). Candidates are every member any delta
    or the persisted set ever pointed at a requested id, followed through
    chains; each is then kept only when its survivor is that id today.
    """

    requested = set(canonical_ids)
    if not requested:
        return {}
    if revision_id is None:
        revision_id = active_entity_graph_revision_id(session, project_id=project_id)
    if revision_id is None:
        return {}
    candidates: set[uuid.UUID] = set()
    frontier = set(requested)
    for _ in range(MAX_MERGE_HOPS):
        pointed = set(
            session.execute(
                text(
                    """
                    SELECT member_entity_id FROM entity_graph_revision_memberships
                    WHERE canonical_entity_id = ANY(CAST(:ids AS uuid[]))
                      AND project_id = :project_id
                      AND member_entity_id != canonical_entity_id
                    UNION
                    SELECT member_entity_id FROM entity_graph_effective_memberships
                    WHERE revision_id = :revision_id
                      AND canonical_entity_id = ANY(CAST(:ids AS uuid[]))
                      AND member_entity_id != canonical_entity_id
                    """
                ),
                {
                    "ids": sorted(frontier, key=str),
                    "project_id": project_id,
                    "revision_id": revision_id,
                },
            ).scalars()
        )
        frontier = pointed - candidates - requested
        candidates |= pointed
        if not frontier:
            break
    else:
        raise MergeChainError(
            f"members of {len(requested)} entities did not close within {MAX_MERGE_HOPS} hops"
        )
    survivor_of = survivor_ids(
        session, project_id=project_id, entity_ids=candidates - requested, revision_id=revision_id
    )
    members: dict[uuid.UUID, list[uuid.UUID]] = {}
    for member, survivor in sorted(survivor_of.items(), key=lambda item: str(item[0])):
        if survivor in requested and survivor != member:
            members.setdefault(survivor, []).append(member)
    return members


def _record_requirements(
    session: Session, entity_ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, uuid.UUID | None]:
    """Each readable entity's record requirement (its access tuple)."""

    return {
        row.id: row.access_tuple_id
        for row in session.execute(
            text("SELECT id, access_tuple_id FROM entities WHERE id = ANY(:ids)"),
            {"ids": list(entity_ids)},
        )
    }


def _may_fold(
    requirement: dict[uuid.UUID, uuid.UUID | None],
    member: uuid.UUID,
    survivor: uuid.UUID,
) -> bool:
    """The fold rule: the member has no record requirement or the survivor's.

    A row the caller cannot read is absent from ``requirement`` and never
    folds, so a member hidden by row security is not mistaken for an
    unrestricted one.
    """

    return (
        member in requirement
        and survivor in requirement
        and requirement[member] in (None, requirement[survivor])
    )


def foldable_members_of(
    session: Session,
    *,
    canonical_ids: Iterable[uuid.UUID],
) -> dict[uuid.UUID, list[uuid.UUID]]:
    """Members whose values a survivor may show to every reader of the survivor.

    A member qualifies when it has no record requirement of its own or the
    survivor's exact one, the rule activation's fold follows. Rows the caller
    cannot read are absent under row security, so they never qualify.
    """

    requested = list(dict.fromkeys(canonical_ids))
    if not requested:
        return {}
    survivors = session.execute(
        text("SELECT id, project_id, access_tuple_id FROM entities WHERE id = ANY(:ids)"),
        {"ids": requested},
    ).all()
    members: dict[uuid.UUID, list[uuid.UUID]] = {}
    for project_id in {row.project_id for row in survivors}:
        members.update(
            members_of(
                session,
                project_id=project_id,
                canonical_ids=[row.id for row in survivors if row.project_id == project_id],
            )
        )
    every_member = [member for ids in members.values() for member in ids]
    if not every_member:
        return {}
    requirement = _record_requirements(session, every_member)
    requirement.update({row.id: row.access_tuple_id for row in survivors})
    foldable: dict[uuid.UUID, list[uuid.UUID]] = {}
    for survivor_id, ids in members.items():
        allowed = [member for member in ids if _may_fold(requirement, member, survivor_id)]
        if allowed:
            foldable[survivor_id] = allowed
    return foldable


def fold_targets(
    session: Session,
    *,
    project_id: uuid.UUID,
    entity_ids: Iterable[uuid.UUID],
    survivors: dict[uuid.UUID, uuid.UUID] | None = None,
) -> dict[uuid.UUID, uuid.UUID]:
    """Each id mapped to the entity a new fact about it should land on.

    That is its survivor when the id may fold onto it (no record requirement
    of its own or the survivor's exact one), else the id itself: a fact about
    a restricted member stays on the member rather than reach every reader of
    an open survivor. ``survivors`` is a ``survivor_ids`` result the caller
    already holds for these ids.
    """

    survivor_of = (
        survivors
        if survivors is not None
        else survivor_ids(session, project_id=project_id, entity_ids=entity_ids)
    )
    merged = {entity: survivor for entity, survivor in survivor_of.items() if entity != survivor}
    if not merged:
        return dict(survivor_of)
    requirement = _record_requirements(session, {*merged, *merged.values()})
    return {
        entity: survivor
        if entity == survivor or _may_fold(requirement, entity, survivor)
        else entity
        for entity, survivor in survivor_of.items()
    }


def answering_ids_by_entity(
    session: Session, entity_ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, list[uuid.UUID]]:
    """Each entity mapped to itself followed by the members it shows, by id.

    Readers keyed by an entity id (comments, notes, tags, proposals, runs)
    match rows stored under any of these ids, so a merge never hides what was
    attached to the merged-away record. One batched member lookup serves the
    whole set; an id no merge touched maps to ``[id]``.
    """

    ids = list(dict.fromkeys(entity_ids))
    members = foldable_members_of(session, canonical_ids=ids)
    return {entity_id: [entity_id, *members.get(entity_id, [])] for entity_id in ids}


def ids_answering_for(session: Session, *, entity_id: uuid.UUID) -> list[uuid.UUID]:
    """``answering_ids_by_entity`` for one entity."""

    return answering_ids_by_entity(session, [entity_id])[entity_id]


__all__ = [
    "MAX_MERGE_HOPS",
    "MergeChainError",
    "answering_ids_by_entity",
    "fold_targets",
    "foldable_members_of",
    "ids_answering_for",
    "members_of",
    "merged_into",
    "merged_member_ids",
    "survivor_ids",
]
