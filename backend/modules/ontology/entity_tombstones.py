"""Write the tombstone before an entity row is hard-deleted (guarantee G1).

Every code path that removes an ``entities`` row calls
:func:`tombstone_entities` in the same transaction, immediately before the
delete, with the reason the row is ending. The contract test
``tests/contracts/ontology/test_entity_tombstone_contract.py`` scans the
backend for entity deletes that do not.

A survivor cannot be hard-deleted while members still point at it:
``canonical_entity_id`` is ``ON DELETE SET NULL``, so deleting the survivor
would turn every member's redirect into nothing. :func:`tombstone_entities`
refuses with the member count instead.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from enum import StrEnum

from sqlalchemy import bindparam, text
from sqlalchemy.dialects.postgresql import ARRAY, UUID
from sqlmodel import Session

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.ontology.branch_visibility import main_owned_sql
from backend.modules.ontology.active_revision_access import active_entity_graph_revision_id
from backend.modules.ontology.entity_survivors import members_of


class TombstoneReason(StrEnum):
    """Why an entity row was hard-deleted."""

    #: Main's row was removed by a branch merge that carried the branch's delete.
    DELETED_BY_BRANCH_MERGE = "deleted_by_branch_merge"
    #: A branch-owned working copy or branch-created entity was discarded.
    BRANCH_CHANGE_DISCARDED = "branch_change_discarded"
    #: The branch that owned the row was purged.
    BRANCH_PURGED = "branch_purged"


class SurvivorDeleteRefused(ValueError):
    """A hard delete named entities that other entities are merged into."""

    def __init__(self, member_counts: dict[uuid.UUID, int]) -> None:
        self.member_counts = member_counts
        detail = ", ".join(
            f"{entity_id} ({count} merged member{'s' if count != 1 else ''})"
            for entity_id, count in sorted(member_counts.items(), key=lambda item: str(item[0]))
        )
        super().__init__(
            "cannot hard-delete a surviving entity while entities are merged into it: "
            f"{detail}. Split or re-point its members first."
        )


_UUID_ARRAY = ARRAY(UUID(as_uuid=True))

# Serialises against anything that would point a member at these rows: a merge
# inserts a membership whose foreign key takes a key-share lock on the survivor,
# which FOR UPDATE conflicts with. Locking before the count means a merge in
# flight is either counted or waits until this transaction ends. Ordered so two
# writers lock in the same order.
_LOCK_SQL = text(
    "SELECT id, project_id FROM entities WHERE id = ANY(:ids) ORDER BY id FOR UPDATE"
).bindparams(bindparam("ids", type_=_UUID_ARRAY))
_PROJECTS_SQL = text("SELECT id, project_id FROM entities WHERE id = ANY(:ids)").bindparams(
    bindparam("ids", type_=_UUID_ARRAY)
)
_TOMBSTONED_SQL = text(
    "SELECT entity_id FROM entity_tombstones WHERE entity_id = ANY(:ids)"
).bindparams(bindparam("ids", type_=_UUID_ARRAY))

# A branch working copy names the Main entity it replaces in the branch's
# change ledger; that entity is the successor of the copy's id.
_TOMBSTONE_SQL = """
    INSERT INTO entity_tombstones (
        tenant_id, entity_id, project_id, reason, successor_id, actor_id,
        access_tuple_id, owning_branch_id, created_at
    )
    SELECT
        entity.tenant_id,
        entity.id,
        entity.project_id,
        :reason,
        (
            SELECT change.logical_resource_id
            FROM project_branch_changes change
            WHERE change.resource_kind = 'entity'
              AND change.resource_id = entity.id
              AND change.logical_resource_id != change.resource_id
            LIMIT 1
        ),
        :actor_id,
        entity.access_tuple_id,
        entity.project_branch_id,
        now()
    FROM entities entity
    WHERE entity.id = ANY(:ids){owned}
    ON CONFLICT (entity_id) DO NOTHING
"""


def surviving_member_counts(
    session: Session,
    entity_ids: Iterable[uuid.UUID],
    *,
    projects: dict[uuid.UUID, uuid.UUID] | None = None,
) -> dict[uuid.UUID, int]:
    """Each id that live entities are merged into, with how many.

    A member counts when the active revision chain redirects it to the id: the
    selected scope's active revision and Main's, the two a read can follow. A
    revision that is inactive or superseded names members no read redirects
    through it, so it never blocks a delete. Members in ``entity_ids`` are
    excluded, so a whole cluster can be deleted in one call, and so are members
    that already have a tombstone.
    """

    ids = list(dict.fromkeys(entity_ids))
    if not ids:
        return {}
    if projects is None:
        projects = {row[0]: row[1] for row in session.execute(_PROJECTS_SQL, {"ids": ids})}
    by_project: dict[uuid.UUID, list[uuid.UUID]] = {}
    for entity_id, project_id in projects.items():
        by_project.setdefault(project_id, []).append(entity_id)
    members: dict[uuid.UUID, set[uuid.UUID]] = {}
    for project_id, canonical_ids in by_project.items():
        with selected_branch_scope(None):
            main_revision = active_entity_graph_revision_id(session, project_id=project_id)
        revisions = {
            active_entity_graph_revision_id(session, project_id=project_id),
            main_revision,
        } - {None}
        for revision_id in revisions:
            found = members_of(
                session, project_id=project_id, canonical_ids=canonical_ids, revision_id=revision_id
            )
            for canonical, member_ids in found.items():
                members.setdefault(canonical, set()).update(member_ids)
    every_member = sorted({m for found in members.values() for m in found}, key=str)
    if every_member:
        gone = set(session.execute(_TOMBSTONED_SQL, {"ids": every_member}).scalars())
        members = {canonical: found - gone for canonical, found in members.items()}
    return {canonical: len(found) for canonical, found in members.items() if found}


def tombstone_entities(
    session: Session,
    entity_ids: Iterable[uuid.UUID],
    *,
    reason: TombstoneReason,
    actor_id: uuid.UUID | None = None,
    main_only: bool = False,
) -> int:
    """Record a tombstone for each entity row about to be hard-deleted.

    Call this immediately before the delete, in the same transaction, with the
    ids the delete will remove. ``main_only`` skips rows a branch owns, for a
    delete that removes only Main's rows. Ids with no row are skipped, and an
    id that already has a tombstone keeps it. The tombstone snapshots the
    entity's record requirement and owning branch, so it is served only to
    callers who could have read the entity.

    The rows are locked first, then checked: it raises
    :class:`SurvivorDeleteRefused` when live entities are merged into any of
    them. Returns the tombstones written.
    """

    ids = sorted(dict.fromkeys(entity_ids), key=str)
    if not ids:
        return 0
    locked = {row[0]: row[1] for row in session.execute(_LOCK_SQL, {"ids": ids})}
    counts = surviving_member_counts(session, ids, projects=locked)
    if counts:
        raise SurvivorDeleteRefused(counts)
    owned = f" AND {main_owned_sql('entity', table='entities')}" if main_only else ""
    result = session.execute(
        text(_TOMBSTONE_SQL.format(owned=owned)).bindparams(bindparam("ids", type_=_UUID_ARRAY)),
        {"ids": ids, "reason": reason.value, "actor_id": actor_id},
    )
    return int(result.rowcount or 0)  # type: ignore[attr-defined]


__all__ = [
    "SurvivorDeleteRefused",
    "TombstoneReason",
    "surviving_member_counts",
    "tombstone_entities",
]
