"""Promoted mappings bring their materialization history to Main.

A branch-created mapping becomes Main per change (``merge_resources``) and its
output becomes Main by membership. Its runs, and the property-index runs that
certify their typed coverage, are what prove that output current and what an
incremental run starts from, and every reader finds them by owner. Moving them
in the flip lets Main's next run of the mapping use the branch's last
certified run: skipped as current when the source did not move, incremental
when it did.

The whole history of each mapping moves, not only its last completed run, so
a later failed branch attempt still invalidates that baseline on Main exactly
as it did on the branch. The work is two set-based statements per merge,
bounded by the branch's runs of the promoted mappings.

A copy-on-write mapping edit is not carried: the branch copy's runs and output
are keyed by the copy's id, while the Main mapping keeps its own id and its
own output. Main's next run of it has no baseline and is a full run.
"""

from __future__ import annotations

import uuid

from sqlalchemy import text
from sqlmodel import Session

from backend.modules.project_branches.merge_entries import MergeCommitEntry
from backend.modules.project_branches.merge_layered_plan import uuid_array
from backend.modules.project_branches.merge_layered_progress import rowcount

#: One literal statement per table (the no-relabel contract resolves the table).
_RELABELS = {
    "mapping_materialization_runs": (
        "UPDATE tabular_ontology_materialization_runs SET project_branch_id = NULL "
        "WHERE mapping_id = ANY(:mappings) AND project_branch_id = :branch"
    ),
    "mapping_property_index_runs": (
        "UPDATE tabular_ontology_property_index_runs SET project_branch_id = NULL "
        "WHERE mapping_id = ANY(:mappings) AND project_branch_id = :branch"
    ),
}


def created_mapping_ids(changes: list[MergeCommitEntry]) -> list[uuid.UUID]:
    """Branch-created mappings the flip promotes (copy-on-write edits excluded)."""

    return sorted(
        change.resource_id
        for change in changes
        if change.resource_kind == "tabular_ontology_mapping"
        and change.change_type != "deleted"
        and change.resource_id == change.logical_resource_id
    )


def promote_mapping_run_history(
    session: Session, *, branch_id: uuid.UUID, mapping_ids: list[uuid.UUID]
) -> dict[str, int]:
    """Relabel the branch's runs of ``mapping_ids`` (and their index runs) to Main."""

    counts = dict.fromkeys(_RELABELS, 0)
    if not mapping_ids:
        return counts
    for counter, statement in _RELABELS.items():
        counts[counter] = rowcount(
            session.execute(
                text(statement).bindparams(uuid_array("mappings")),
                {"mappings": mapping_ids, "branch": branch_id},
            )
        )
    return counts


__all__ = ["created_mapping_ids", "promote_mapping_run_history"]
