"""The flip of a layered merge: one transaction, bounded by the changes.

After the pre-flip batches every row still labelled with the branch is one
the merge accepts. The flip then, in order:

1. reads the per-change commit entries (edits of Main rows, deletions,
   non-graph resources) and plans the copy-on-write remaps;
2. deletes the Main rows the branch's rows replace: twins of facts written
   on untouched Main rows in unique-keyed tables and their duplicate subject
   assignments (``merge_layered_foreign``), twins of rebased facts, and
   superseded time-series publications;
3. writes the member row, after which the branch's rows are Main, and makes
   the branch's identity-resolution head Main's active revision when it
   fast-forwards Main's (``merge_graph_revisions``);
4. re-points every reference the member keeps from working copies to their
   Main rows (``merge_layered_references``), applies graph edits set-based
   into the logical Main rows (only where Main is unchanged since readiness,
   ``merge_layered_recheck``), runs the per-change path for every other
   resource, and hard-deletes the effective tombstones (relationships, then
   entities);
5. relabels by reference what Main rows now cite (projection runs, operation
   runs, provenance operations, edge corrections, materializations, property
   definitions), moves promoted mappings' run history and promoted assets'
   materialization events and promoted documents' extraction runs to Main
   (``merge_mapping_runs``, ``merge_materializations``,
   ``merge_graph_executions``) and promotes resolution contracts.

Branch-created rows are not written at all.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session

from backend.core.ontology.branch_visibility import main_owned_sql
from backend.models.project_branches import (
    ProjectBranch,
    ProjectBranchCommit,
    ProjectBranchMergeRun,
)
from backend.modules.ontology.entity_tombstones import TombstoneReason, tombstone_entities
from backend.modules.ontology.foreign_inbound import (
    inbound_links_for_entities,
    retire_with_foreign_links,
)
from backend.modules.project_branches.commit_tree import tree_subquery
from backend.modules.project_branches.foreign_link_checks import lock_and_check_foreign_targets
from backend.modules.project_branches.merge_entries import (
    ACKNOWLEDGE_TYPE_DEPENDENTS,
    MergeCommitEntry,
)
from backend.modules.project_branches.merge_graph_executions import (
    promote_extraction_runs,
    promoted_documents,
)
from backend.modules.project_branches.merge_graph_revisions import flip_graph_revisions
from backend.modules.project_branches.merge_input_writes import lock_merge_inputs, merge_input_actor
from backend.modules.project_branches.merge_layered_audit import (
    bind_change_provenance_many,
    emit_merge_events_many,
    record_manifest_operation,
)
from backend.modules.project_branches.merge_layered_foreign import promote_foreign_facts
from backend.modules.project_branches.merge_layered_main_rows import (
    delete_replaced_main_rows,
    refuse_key_collisions,
    relabel_by_reference,
)
from backend.modules.project_branches.merge_layered_plan import (
    GRAPH_TABLES,
    LayeredState,
    uuid_array,
)
from backend.modules.project_branches.merge_layered_profile_layers import (
    profile_entities_to_refold,
    refold_merged_profile_layers,
)
from backend.modules.project_branches.merge_layered_progress import (
    StatementDone,
    ignore,
    rowcount,
)
from backend.modules.project_branches.merge_layered_recheck import (
    apply_graph_edits,
    flip_span,
    recheck_other_edits,
)
from backend.modules.project_branches.merge_layered_references import (
    plan_remaps,
    remap_to_main_rows,
)
from backend.modules.project_branches.merge_layered_timeseries import (
    replace_timeseries_publications,
)
from backend.modules.project_branches.merge_mapping_copies import refuse_mapping_on_working_table
from backend.modules.project_branches.merge_mapping_runs import (
    created_mapping_ids,
    promote_mapping_run_history,
)
from backend.modules.project_branches.merge_materializations import (
    promote_materialization_history,
    promote_referenced_materializations,
)
from backend.modules.project_branches.merge_membership import join_main
from backend.modules.project_branches.merge_operation_runs import (
    promote_operation_events,
    promote_operation_input_snapshots,
    promote_operation_runs,
)
from backend.modules.project_branches.merge_provenance import (
    bind_branch_merge_change_provenance,
    promote_accepted_provenance,
)
from backend.modules.project_branches.merge_resources import (
    promote_change,
    resource_exists_on_main,
)
from backend.modules.project_branches.merge_tombstones import prepare_absent_graph_deletions
from backend.modules.project_branches.merge_type_dependents import (
    require_merge_type_dependents_acknowledged,
)
from backend.modules.project_branches.merge_vocabulary import promote_property_definitions

Checkpoint = Callable[[], None] | None


def per_change_entries(
    session: Session, commit: ProjectBranchCommit, skipped: set[tuple[str, uuid.UUID]]
) -> list[MergeCommitEntry]:
    """Entries promoted one by one, in today's order: entity deletions last."""

    entry = tree_subquery(commit, name="entry", per_change_only=True)
    statement = (
        select(
            entry.c.id,
            entry.c.resource_kind,
            entry.c.resource_id,
            entry.c.logical_resource_id,
            entry.c.display_name,
            entry.c.change_type,
            entry.c.fingerprint,
        )
        .where(
            text(
                "NOT EXISTS (SELECT 1 FROM pg_temp._branch_merge_absent_deletions AS absent "
                "WHERE absent.id = entry.id)"
            )
        )
        .order_by(entry.c.resource_kind, entry.c.display_name)
    )
    changes = [
        MergeCommitEntry(*row)
        for row in session.execute(statement)
        if (row.resource_kind, row.resource_id) not in skipped
    ]
    return [
        change
        for change in changes
        if not (change.resource_kind == "entity" and change.change_type == "deleted")
    ] + [
        change
        for change in changes
        if change.resource_kind == "entity" and change.change_type == "deleted"
    ]


def _delete_tombstoned(
    session: Session,
    deletions: list[MergeCommitEntry],
    done: StatementDone,
    *,
    actor_id: uuid.UUID | None,
) -> None:
    for kind in ("relationship", "entity"):
        ids = [change.logical_resource_id for change in deletions if change.resource_kind == kind]
        if not ids:
            continue
        table = GRAPH_TABLES[kind]
        if kind == "entity":
            # Entities other projects link to are archived and tombstoned, never
            # deleted: their links must keep resolving to a deleted record. Lock
            # the rows first, in id order: a link written into one of them holds
            # a shared lock on it until it commits, so the probe below either sees
            # that link or the link waits and then fails on the deleted row.
            session.execute(
                text(
                    "SELECT e.id FROM entities e WHERE e.id = ANY(:ids) "
                    f"AND {main_owned_sql('e', table='entities')} ORDER BY e.id FOR UPDATE"
                ).bindparams(uuid_array("ids")),
                {"ids": ids},
            )
            linked = inbound_links_for_entities(session, ids)
            retire_with_foreign_links(session, list(linked), actor_id=actor_id)
            ids = [entity_id for entity_id in ids if entity_id not in linked]
            if not ids:
                continue
            # A deleted entity leaves its tombstone; an id it was the survivor of
            # cannot be deleted (the merge refuses, naming the members).
            tombstone_entities(
                session,
                ids,
                reason=TombstoneReason.DELETED_BY_BRANCH_MERGE,
                actor_id=actor_id,
                main_only=True,
            )
        statement = text(
            f"DELETE FROM {table} main WHERE main.id = ANY(:ids) "
            f"AND {main_owned_sql('main', table=table)}"
        ).bindparams(uuid_array("ids"))
        try:
            with session.begin_nested():
                result = session.execute(statement, {"ids": ids})
        except IntegrityError as exc:
            if getattr(exc.orig, "pgcode", None) != "23503":
                raise
            raise ValueError(
                f"Cannot merge: a record this branch deletes from {table} is still referenced "
                "by another record. Remove that reference, then merge again."
            ) from exc
        done(f"flip.tombstones.{table}", rowcount(result))


def _merged_counts(session: Session, branch_id: uuid.UUID) -> dict[str, int]:
    """Branch-created graph resources that merged, counted from the member's ledger."""

    rows = session.execute(
        text(
            "SELECT resource_kind, count(*) FROM project_branch_changes "
            "WHERE branch_id = :branch AND resource_kind IN ('entity', 'relationship') "
            "AND resource_id = logical_resource_id AND change_type <> 'deleted' "
            "GROUP BY resource_kind"
        ),
        {"branch": branch_id},
    ).all()
    return {kind: int(count) for kind, count in rows}


def run_flip(
    session: Session,
    *,
    branch: ProjectBranch,
    run: ProjectBranchMergeRun,
    commit: ProjectBranchCommit,
    state: LayeredState,
    checkpoint: Checkpoint,
    done: StatementDone = ignore,
) -> dict[str, Any]:
    """Everything that makes the merge visible; the caller commits it.

    ``done`` is called after each statement or step with its stage name
    (``flip.<step>[.<table>]``) and the rows it wrote, so the run's stage
    timings show where the flip spends its time.
    """

    step = done
    lock_merge_inputs(session, run)
    lock_and_check_foreign_targets(session, branch.id)
    skipped = set(state.skipped)
    absent = prepare_absent_graph_deletions(session, branch, commit)
    step("flip.absent_deletions", int(absent.get("count", 0)))
    changes = per_change_entries(session, commit, skipped)
    step("flip.per_change_entries", len(changes))
    require_merge_type_dependents_acknowledged(
        session,
        project_id=branch.project_id,
        changes=changes,
        acknowledged=bool((run.report or {}).get(ACKNOWLEDGE_TYPE_DEPENDENTS)),
    )
    graph_edits = [
        change
        for change in changes
        if change.resource_kind in GRAPH_TABLES
        and change.change_type != "deleted"
        and change.resource_id != change.logical_resource_id
    ]
    graph_deletions = [
        change
        for change in changes
        if change.resource_kind in GRAPH_TABLES and change.change_type == "deleted"
    ]
    graph_ids = {change.id for change in (*graph_edits, *graph_deletions)}
    others = [change for change in changes if change.id not in graph_ids]
    refuse_mapping_on_working_table(
        session,
        branch,
        [
            change.resource_id
            for change in others
            if change.resource_kind == "tabular_ontology_mapping"
            and change.change_type != "deleted"
        ],
    )
    edits = [
        change
        for change in changes
        if change.change_type != "deleted" and change.resource_id != change.logical_resource_id
    ]
    span = flip_span(session, state.readiness_xid)
    # Locked until commit: Main cannot change them between this check and the
    # per-change promotion below.
    other_edits = [c for c in edits if c.id not in graph_ids]
    recheck_other_edits(session, branch, commit, other_edits)
    step("flip.recheck_other_edits", len(other_edits))
    plan_remaps(session, branch.id, state.residual_branch_id, edits)
    step("flip.plan_remaps", len(edits))
    # Read while the registry still names the branch's targets.
    profile_entities = profile_entities_to_refold(session, branch.id, changes)
    step("flip.profile_entities", len(profile_entities))
    # Before the collision check: a promoted contribution replaces Main's.
    foreign = promote_foreign_facts(session, branch, step)
    refuse_key_collisions(session, branch.id, step)
    _checkpoint(checkpoint)

    replaced = delete_replaced_main_rows(session, branch.id, step)
    timeseries = replace_timeseries_publications(
        session,
        branch_id=branch.id,
        residual_id=state.residual_branch_id,
        project_id=branch.project_id,
        tenant_id=branch.tenant_id,
    )
    step("flip.timeseries_publications", sum(timeseries.values()))
    merged = _merged_counts(session, branch.id)
    if merged:
        record_manifest_operation(
            session,
            branch=branch,
            run=run,
            commit=commit,
            entity_count=merged.get("entity", 0),
            relationship_count=merged.get("relationship", 0),
        )
    step("flip.merged_counts", sum(merged.values()))
    residual = session.get(ProjectBranch, state.residual_branch_id)
    if residual is None:
        raise ValueError("the merge's residual branch no longer exists")
    join_main(session, branch=branch, run=run, commit=commit, residual=residual)
    step("flip.join_main", 1)
    graph_revisions = flip_graph_revisions(
        session, branch, state, step, actor_id=merge_input_actor(run)
    )
    _checkpoint(checkpoint)

    remap_to_main_rows(session, branch.id, step, run=run)
    precreated = bind_change_provenance_many(
        session, branch, run, commit, [*graph_edits, *graph_deletions]
    )
    step("flip.change_provenance", len(graph_edits) + len(graph_deletions))
    edit_counts: dict[str, int] = {}
    for change in graph_edits:
        edit_counts[change.resource_kind] = edit_counts.get(change.resource_kind, 0) + 1
    apply_graph_edits(session, branch=branch, commit=commit, counts=edit_counts, span=span)
    step("flip.graph_edits", len(graph_edits))
    promoted: dict[str, int] = dict(merged)
    committed_entity_ids = {
        change.resource_id
        for change in changes
        if change.resource_kind == "entity" and change.change_type != "deleted"
    }
    for change in others:
        _checkpoint(checkpoint)
        precreated.add(bind_branch_merge_change_provenance(session, branch, run, commit, change))
        promote_change(session, branch, change, committed_entity_ids=committed_entity_ids, run=run)
    step("flip.per_change_promotions", len(others))
    mapping_runs = promote_mapping_run_history(
        session, branch_id=branch.id, mapping_ids=created_mapping_ids(others)
    )
    step("flip.mapping_run_history", sum(mapping_runs.values()))
    extraction_runs = promote_extraction_runs(
        session, branch_id=branch.id, documents=promoted_documents(others)
    )
    step("flip.extraction_runs", sum(extraction_runs.values()))
    _delete_tombstoned(session, graph_deletions, step, actor_id=run.requested_by)
    emit_merge_events_many(session, branch, run, commit, changes)
    for change in changes:
        promoted[change.resource_kind] = promoted.get(change.resource_kind, 0) + 1
    session.flush()
    step("flip.merge_events", len(changes))
    # The ledger has merged: a promoted profile copied its edit layers when the
    # branch built it, so make them equal the merged ledger again.
    profile_layers = refold_merged_profile_layers(session, profile_entities, step)
    _checkpoint(checkpoint)

    accepted = {
        (change.resource_kind, change.logical_resource_id)
        for change in changes
        if change.change_type != "deleted"
    }
    provenance = promote_accepted_provenance(
        session,
        branch=branch,
        run=run,
        commit=commit,
        accepted=accepted,
        precreated_operations=precreated,
        resource_exists_on_main=resource_exists_on_main,
    )
    step("flip.accepted_provenance", 0)
    entity_edits = {
        change.resource_id: change.logical_resource_id
        for change in graph_edits
        if change.resource_kind == "entity"
    }
    operation_runs = promote_operation_runs(
        session,
        branch_id=branch.id,
        entity_ids=entity_edits,
        operation_type_ids={
            change.resource_id: change.logical_resource_id
            for change in changes
            if change.resource_kind == "operation_type" and change.change_type != "deleted"
        },
        committed_run_ids={
            change.resource_id
            for change in changes
            if change.resource_kind == "ontology_operation" and change.change_type != "deleted"
        },
    )
    step("flip.operation_runs", len(operation_runs))
    by_reference = relabel_by_reference(session, branch.id, operation_runs, step)
    operation_events = promote_operation_events(
        session, branch_id=branch.id, operation_run_ids=operation_runs
    )
    step("flip.operation_events", operation_events)
    operation_input_snapshots = promote_operation_input_snapshots(
        session, branch_id=branch.id, operation_run_ids=operation_runs
    )
    step("flip.operation_input_snapshots", operation_input_snapshots)
    materialization_history = promote_materialization_history(session, branch.id, changes)
    step("flip.materialization_history", materialization_history)
    materializations = promote_referenced_materializations(session, branch.id)
    step("flip.source_materializations", materializations)
    property_definitions = promote_property_definitions(session, branch)
    step("flip.property_definitions", property_definitions)
    facts: dict[str, Any] = {
        "replaced_main_rows": replaced,
        "replaced_by_foreign_facts": foreign,
        "profile_layers_rebuilt": profile_layers,
        **timeseries,
        **mapping_runs,
        **extraction_runs,
        **by_reference,
        "operation_runs": len(operation_runs),
        "operation_events": operation_events,
        "operation_input_snapshots": operation_input_snapshots,
        "materialization_history": materialization_history,
        "source_materializations": materializations,
        "property_definitions": property_definitions,
    }
    return {
        "promoted": promoted,
        "skipped_already_absent": absent,
        "provenance": provenance,
        "entity_facts": facts,
        "graph_edits": edit_counts,
        "graph_deletions": len(graph_deletions),
        "graph_revisions": graph_revisions,
    }


def _checkpoint(checkpoint: Checkpoint) -> None:
    if checkpoint is not None:
        checkpoint()


__all__ = ["per_change_entries", "run_flip"]
