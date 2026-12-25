"""Carry materialization events a merge makes Main's to Main.

Two kinds move: the events of assets the merge promotes (their history), and
source materializations promoted rows reference.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable

from sqlalchemy import bindparam, exists, or_, select, text, update
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.types import String
from sqlmodel import Session, SQLModel

import backend.models.registry  # noqa: F401 -- load complete model metadata
from backend.core.ontology.branch_visibility import main_owned_sql
from backend.modules.project_branches.merge_entries import MergeCommitEntry
from backend.modules.project_branches.merge_layered_plan import uuid_array
from backend.modules.project_branches.merge_layered_progress import rowcount

#: Entities and relationships become Main by membership and are audited per
#: change; their events are not an asset's Library history.
_GRAPH_KINDS = frozenset({"entity", "relationship"})
_PROMOTE_HISTORY = (
    "UPDATE asset_materializations SET project_branch_id = NULL, asset_id = promoted.main_id "
    "FROM unnest(:kinds, :branch_ids, :main_ids) AS promoted(kind, branch_id, main_id) "
    "WHERE asset_materializations.project_branch_id = :branch "
    "AND asset_materializations.asset_kind = promoted.kind "
    "AND asset_materializations.asset_id = promoted.branch_id"
)


def promote_materialization_history(
    session: Session, branch_id: uuid.UUID, changes: Iterable[MergeCommitEntry]
) -> int:
    """Move the branch's materialization events of promoted assets to Main.

    A promoted asset's history is when its content was really produced; the
    Library's "last materialized" and lineage staleness read it, so Main must
    show the times the branch showed, not the merge's. A copy-on-write
    working copy's events describe the content its Main row now holds, so
    they land on the Main id. One set-based statement, bounded by the
    branch's events of the promoted assets (``project_branch_id`` index).
    """

    promoted = [
        (change.resource_kind, change.resource_id, change.logical_resource_id)
        for change in changes
        if change.change_type != "deleted" and change.resource_kind not in _GRAPH_KINDS
    ]
    if not promoted:
        return 0
    kinds, branch_ids, main_ids = (list(column) for column in zip(*promoted))
    return rowcount(
        session.execute(
            text(_PROMOTE_HISTORY).bindparams(
                bindparam("kinds", type_=ARRAY(String)),
                uuid_array("branch_ids"),
                uuid_array("main_ids"),
            ),
            {"kinds": kinds, "branch_ids": branch_ids, "main_ids": main_ids, "branch": branch_id},
        )
    )


def promote_referenced_materializations(session: Session, branch_id: uuid.UUID) -> int:
    """Move branch materialization events to Main when Main rows reference them.

    A materialization is provenance, not disposable branch scratch state, once
    a promoted row points at it. Leaving it branch-scoped makes the purge delete
    it with ``ON DELETE SET NULL`` fan-out across the graph, which both erases
    lineage and turns a handful of deletes into multi-minute table updates.

    Member rows of layered tables count as Main references: a merge leaves the
    rows it promotes labelled with the member.
    """

    materializations = SQLModel.metadata.tables["asset_materializations"]
    main_references = []
    for table in SQLModel.metadata.sorted_tables:
        if "source_materialization_id" not in table.c:
            continue
        predicate = table.c["source_materialization_id"] == materializations.c.id
        if "project_branch_id" in table.c:
            predicate = predicate & text(main_owned_sql(table.name, table=table.name))
        main_references.append(exists(select(1).select_from(table).where(predicate)))

    if not main_references:
        return 0
    result = session.execute(
        update(materializations)
        .where(
            materializations.c.project_branch_id == branch_id,
            or_(*main_references),
        )
        .values(project_branch_id=None)
    )
    return int(getattr(result, "rowcount", 0) or 0)


__all__ = ["promote_materialization_history", "promote_referenced_materializations"]
