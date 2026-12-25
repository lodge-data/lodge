"""Which branch entity changes identity resolution merged, and into what.

A merge on a branch is a revision membership: the merged-away record keeps its
ledger row (it was created or changed like any other change) and the branch's
active revision maps it to its survivor. A review reads that mapping so the
merge shows on both records it touched: the merged-away one names its survivor,
and the survivor says how many records it absorbed.

A ledger row is matched by its own record id and by the Main record it copies,
because a branch revision may merge either.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from typing import Any, Optional

from pydantic import BaseModel
from sqlalchemy import false, or_, text
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.project_branches import ProjectBranch, ProjectBranchChange
from backend.modules.ontology.active_revision_access import active_entity_graph_revision_id
from backend.modules.ontology.entity_survivors import (
    members_of,
    merged_member_ids,
    survivor_ids,
)
from backend.modules.project_branches.review_access import ChangeAccess

ENTITY_KIND = "entity"

_SURVIVOR_NAMES_SQL = text(
    "SELECT id, canonical_name FROM entities "
    "WHERE id = ANY(CAST(:ids AS uuid[])) AND project_id = :project_id"
)


class BranchChangeSurvivorRead(BaseModel):
    entity_id: uuid.UUID
    display_name: str
    #: The survivor's own change on this branch, when it has one.
    change_id: Optional[uuid.UUID] = None


class BranchChangeMergeRead(BaseModel):
    """What identity resolution did to a changed entity on this branch."""

    #: The record this one was merged into.
    merged_into: Optional[BranchChangeSurvivorRead] = None
    #: Merged into a record the caller cannot open, which is not named.
    merged_into_hidden: bool = False
    #: How many records were merged into this one.
    absorbed_count: int = 0


def branch_revision_id(session: Session, branch: ProjectBranch) -> uuid.UUID | None:
    """The entity graph revision the branch reads: its own, else Main's."""

    with project_branch_scope(branch.id):
        return active_entity_graph_revision_id(session, project_id=branch.project_id)


def merged_change_clause(model: Any, revision_id: uuid.UUID | None) -> Any:
    """Ledger (or commit tree) rows whose entity the revision merged away.

    The revision's effective membership set joined to the rows in SQL, so the
    filter and its count hold across every page.
    """

    if revision_id is None:
        return false()
    members = merged_member_ids(revision_id)
    return (col(model.resource_kind) == ENTITY_KIND) & or_(
        col(model.resource_id).in_(members),
        col(model.logical_resource_id).in_(members),
    )


def _record_ids(row: Any) -> set[uuid.UUID]:
    return {row.resource_id, row.logical_resource_id}


def _survivor_names(
    session: Session, branch: ProjectBranch, ids: set[uuid.UUID]
) -> dict[uuid.UUID, str]:
    if not ids:
        return {}
    rows = session.execute(
        _SURVIVOR_NAMES_SQL, {"ids": list(ids), "project_id": branch.project_id}
    ).all()
    return {row.id: row.canonical_name for row in rows}


def _survivor_changes(
    session: Session, branch: ProjectBranch, ids: set[uuid.UUID]
) -> dict[uuid.UUID, uuid.UUID]:
    """Each survivor's own change on the branch, by its record or Main record id."""

    if not ids:
        return {}
    rows = session.exec(
        select(
            ProjectBranchChange.id,
            ProjectBranchChange.resource_id,
            ProjectBranchChange.logical_resource_id,
        ).where(
            ProjectBranchChange.branch_id == branch.id,
            ProjectBranchChange.resource_kind == ENTITY_KIND,
            or_(
                col(ProjectBranchChange.resource_id).in_(ids),
                col(ProjectBranchChange.logical_resource_id).in_(ids),
            ),
        )
    ).all()
    found: dict[uuid.UUID, uuid.UUID] = {}
    for change_id, resource_id, logical_id in rows:
        for record_id in {resource_id, logical_id} & ids:
            found.setdefault(record_id, change_id)
    return found


def change_merges(
    session: Session,
    branch: ProjectBranch,
    access: ChangeAccess,
    rows: Sequence[Any],
    revision_id: uuid.UUID | None,
) -> dict[uuid.UUID, BranchChangeMergeRead]:
    """Merge facts for one page of entity rows, keyed by row id.

    A fixed number of batched lookups whatever the page size. Rows no merge
    touched are absent. A survivor the caller may not open is never named.
    """

    ids_by_row = {row.id: _record_ids(row) for row in rows if row.resource_kind == ENTITY_KIND}
    if revision_id is None or not ids_by_row:
        return {}
    survivor_of = survivor_ids(
        session,
        project_id=branch.project_id,
        entity_ids=set().union(*ids_by_row.values()),
        revision_id=revision_id,
    )
    survivor_by_row: dict[uuid.UUID, uuid.UUID] = {}
    for row_id, ids in ids_by_row.items():
        survivors = {survivor_of.get(record_id, record_id) for record_id in ids} - ids
        if survivors:
            survivor_by_row[row_id] = min(survivors, key=str)
    kept = {row_id: ids for row_id, ids in ids_by_row.items() if row_id not in survivor_by_row}
    members = members_of(
        session,
        project_id=branch.project_id,
        canonical_ids=set().union(*kept.values()) if kept else set(),
        revision_id=revision_id,
    )
    named = set(survivor_by_row.values())
    hidden = {
        record_id for _, record_id in access.hidden_resources((ENTITY_KIND, s) for s in named)
    }
    names = _survivor_names(session, branch, named - hidden)
    survivor_changes = _survivor_changes(session, branch, set(names))

    merges: dict[uuid.UUID, BranchChangeMergeRead] = {}
    for row_id, survivor in survivor_by_row.items():
        if survivor in names:
            merges[row_id] = BranchChangeMergeRead(
                merged_into=BranchChangeSurvivorRead(
                    entity_id=survivor,
                    display_name=names[survivor],
                    change_id=survivor_changes.get(survivor),
                )
            )
        else:
            merges[row_id] = BranchChangeMergeRead(merged_into_hidden=True)
    for row_id, ids in kept.items():
        absorbed = set().union(*(members.get(record_id, []) for record_id in ids)) - ids
        if absorbed:
            merges[row_id] = BranchChangeMergeRead(absorbed_count=len(absorbed))
    return merges


__all__ = [
    "BranchChangeMergeRead",
    "BranchChangeSurvivorRead",
    "branch_revision_id",
    "change_merges",
    "merged_change_clause",
]
