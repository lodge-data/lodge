"""Merge a branch into layered Main: the one merge path.

The phases of docs/architecture/project-branch-layered-main.md: freeze (the enqueue marks
the branch ``merging``), readiness, plan, pre-flip batches
(``merge_layered_batches``) and the flip (``merge_layered_flip``). Readiness
and the residual branch are recorded in the run report before the first batch,
so a run that resumes on another worker continues from the stages it finished
instead of checking a half-evicted branch again. A cancelled or failed run is
handed back by ``restore_unfinished_merge``, which the run release calls.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

from sqlmodel import Session

from backend.core.network.projections.store import invalidate_main_network_graph_projections
from backend.models.base import utcnow
from backend.models.project_branches import (
    ProjectBranch,
    ProjectBranchCommit,
    ProjectBranchMergeRun,
)
from backend.modules.project_branches.branch_checks import branch_checks_with_conflicts
from backend.modules.project_branches.branch_overlap_checks import branch_overlap_checks
from backend.modules.project_branches.branch_runs import CommitFence
from backend.modules.project_branches.commit_tree import commit_tree, entries_of_kinds
from backend.modules.project_branches.foreign_link_checks import (
    deleted_entity_ids,
    foreign_link_targets_check,
    inbound_link_check,
)
from backend.modules.project_branches.foreign_target_triggers import uncovered_tables
from backend.modules.project_branches.merge_annotations import promote_annotations
from backend.modules.project_branches.merge_graph_revisions import (
    plan_graph_revisions,
    relabel_memberships,
)
from backend.modules.project_branches.merge_layered_batches import (
    evict_foreign_lineage,
    evict_residual,
    move_unmerged_ledger,
    rebase_working_copy_facts,
)
from backend.modules.project_branches.merge_layered_flip import run_flip
from backend.modules.project_branches.merge_layered_foreign import evict_duplicate_evidence
from backend.modules.project_branches.merge_layered_foreign_report import foreign_facts_check
from backend.modules.project_branches.merge_layered_plan import (
    RESIDUAL_STAGES,
    STAGES,
    LayeredState,
    load_state,
    save_state,
    unfinished_state,
)
from backend.modules.project_branches.merge_layered_progress import LayeredProgress
from backend.modules.project_branches.merge_layered_readiness import (
    ensure_foreign_targets_registered,
    ledger_parity_check,
    readiness_watermark,
)
from backend.modules.project_branches.merge_layered_recheck import FlipDiverged
from backend.modules.project_branches.merge_layered_restore import restore_preflip
from backend.modules.project_branches.merge_mapping_copies import refuse_mapping_on_working_table
from backend.modules.project_branches.merge_membership import create_residual_branch
from backend.modules.project_branches.merge_readiness import prepare_merge_readiness
from backend.modules.project_branches.merge_resolution_contracts import (
    branch_resolution_contracts,
    promote_branch_resolution_contract,
)
from backend.modules.project_branches.merge_resolution_history import (
    decision_conflict_check,
    promote_resolution_history,
)
from backend.modules.project_branches.merge_serving_readiness import serving_citation_check
from backend.modules.project_branches.merge_source_writeback import write_back_after_merge
from backend.modules.project_branches.merge_verification import (
    PENDING,
    RESUMED_AFTER_BATCHES,
    BranchSnapshot,
    capture_branch_snapshot,
    verify_merge,
)
from backend.modules.project_branches.purge import Checkpoint, ProgressCallback
from backend.modules.project_branches.run_kind import apply_branch_run_timeouts
from backend.modules.project_branches.stage_state import uncommitted_changes


def execute_layered_merge(
    session: Session,
    *,
    branch: ProjectBranch,
    run: ProjectBranchMergeRun,
    publish_progress: ProgressCallback,
    checkpoint: Checkpoint,
    commit_fence: CommitFence,
) -> dict[str, Any]:
    # Counts on from what the run already published (a resumed attempt,
    # readiness, the backfill), or no stage after them moves the clock.
    progress = LayeredProgress(publish_progress, int(run.work_units_done or 0))

    def commit_batch() -> None:
        commit_fence(session)
        session.commit()
        apply_branch_run_timeouts(session)

    state = load_state(run)
    if state is not None and state.restoring:
        # Stopped while handing the branch back: finish that, then fail.
        restore_unfinished_merge(session, run, commit_batch, progress=progress)
        commit_batch()
        raise ValueError("the merge had stopped; its branch has been handed back")
    if checkpoint is not None:
        checkpoint()
    state = state or _adopt_unfinished(session, branch, run, commit_batch, progress)
    if state is None:
        ensure_foreign_targets_registered(
            session,
            branch=branch,
            run=run,
            commit_batch=commit_batch,
            checkpoint=checkpoint,
            publish=lambda count: progress.done("registry_backfill", count),
        )
        state = _plan(
            session,
            branch=branch,
            run=run,
            checkpoint=checkpoint,
            publish=progress.phase(),
            commit_fence=commit_fence,
        )
        commit_batch()
    commit = _commit(session, branch, run)
    # The branch view the verification compares Main with after the flip,
    # read as readiness left it: the pre-flip batches below rewrite the branch
    # (a resumed run past them cannot read it). Its own session, so it holds
    # nothing the batches or the flip wait on.
    snapshot = (
        capture_branch_snapshot(session, branch=branch, commit=commit)
        if not state.done
        else BranchSnapshot(error=RESUMED_AFTER_BATCHES)
    )
    progress.done("verify_branch_capture", 0)

    def step(stage: str, count: int) -> None:
        progress.done(stage, count)
        save_state(session, run, state)
        commit_batch()
        if checkpoint is not None:
            checkpoint()

    stages: dict[str, Callable[[], int]] = {
        "evict_registry": lambda: evict_duplicate_evidence(session, branch, state, step),
        "evict_residual": lambda: evict_residual(session, branch, commit, state, step, run=run),
        "move_ledger": lambda: move_unmerged_ledger(session, branch, state, step, run=run),
        "evict_foreign_lineage": lambda: evict_foreign_lineage(session, branch, state, step),
        "rebase": lambda: rebase_working_copy_facts(session, branch, commit, state, step),
        "promote_graph_revisions": lambda: relabel_memberships(session, branch, state, step),
    }
    written: dict[str, int] = {}
    for stage in STAGES:
        if stage in state.done:
            continue
        written[stage] = stages[stage]()
        state.done.append(stage)
        step(stage, 0)

    try:
        flip = run_flip(
            session,
            branch=branch,
            run=run,
            commit=commit,
            state=state,
            checkpoint=checkpoint,
            done=progress.done,
        )
    except FlipDiverged as diverged:
        # Nothing of the flip survives; keep why, then fail so the run
        # release hands the branch back.
        session.rollback()
        session.refresh(run)
        run.report = {**(run.report or {}), "flip_recheck": diverged.as_report()}
        session.add(run)
        commit_batch()
        raise
    resolution_contracts = branch_resolution_contracts(
        session, branch=branch, actor_id=run.requested_by
    )
    for contract in resolution_contracts:
        promote_branch_resolution_contract(session, contract=contract, actor_id=run.requested_by)
        session.flush()
    progress.done("flip.resolution_contracts", len(resolution_contracts))
    # After the contracts: promoted runs name Main's version of their contract.
    resolution_history = promote_resolution_history(
        session, branch, progress.done, residual_id=state.residual_branch_id
    )
    annotations = promote_annotations(session, branch.id, state.residual_branch_id, progress.done)
    # Derived-state refresh: Main's graph changed in ways no input watermark
    # records (membership, eviction, a promoted branch projection), so each
    # layer's next build is a full one. In the flip transaction, so a merge
    # that commits always leaves Main's projections marked.
    invalidated = invalidate_main_network_graph_projections(
        session, project_id=branch.project_id, tenant_id=branch.tenant_id
    )
    progress.done("flip.network_projections", invalidated)
    left_out, left_out_examples = uncommitted_changes(session, state.residual_branch_id)
    requested_retain = (run.report or {}).get("retain_source") is True
    state.done.append("flip")
    report = {
        **(run.report or {}),
        "action": "merge",
        "commit_id": str(commit.id),
        **flip,
        "skipped_already_in_main": _skipped_report(session, commit, state.skipped),
        "resolution_contracts": len(resolution_contracts),
        "resolution_history": resolution_history,
        "annotations": annotations,
        "layered": {**state.as_json(), "preflip_rows_written": written},
        "membership": {"residual_branch_id": str(state.residual_branch_id)},
        # ``git status`` after the merge: the changes it left out, recoverable.
        "left_out": {"changes": left_out, "examples": left_out_examples},
        "retain_source": True,
        # The member's rows are Main's until compaction, so its purge waits.
        "purge_deferred_until_compaction": not requested_retain,
        # Replaced below once Main is read; a retry that finds it still
        # pending knows the verification was interrupted.
        "verification": {"status": PENDING},
        # Set to done once the branch's edits are written to their sources.
        "source_writeback": {"status": PENDING},
    }
    branch.merged_at = utcnow()
    branch.merged_by = run.requested_by
    branch.archived_at = None if requested_retain else utcnow()
    run.report = report
    session.add(run)
    session.add(branch)
    commit_fence(session)
    session.commit()
    # Main now shows the merge; the verification runs after, outside the flip.
    report = {
        **report,
        "verification": verify_merge(
            session,
            branch=branch,
            run_id=run.id,
            snapshot=snapshot,
            residual_rows=sum(written.get(stage, 0) for stage in RESIDUAL_STAGES),
        ),
    }
    progress.done("verify_main", 0)
    run.report = report
    session.add(run)
    commit_fence(session)
    session.commit()
    # Main holds the branch's edits now: write them to their sources, as Main edits are.
    report = write_back_after_merge(
        session, branch=branch, run=run, checkpoint=checkpoint, commit_fence=commit_fence
    )
    progress.done("source_writeback", 0)
    return report


def _skipped_report(
    session: Session, commit: ProjectBranchCommit, skipped: list[tuple[str, uuid.UUID]]
) -> list[dict[str, str]]:
    """The committed resources already in Main, by name, as the operator reviewed them."""

    names = {
        (kind, resource_id): name
        for kind, resource_id, name in commit_tree(
            session,
            commit,
            columns=["resource_kind", "resource_id", "display_name"],
            keys=skipped,
        )
    }
    return [
        {"kind": kind, "name": names.get((kind, row_id), ""), "resource_id": str(row_id)}
        for kind, row_id in skipped
    ]


def _plan(
    session: Session,
    *,
    branch: ProjectBranch,
    run: ProjectBranchMergeRun,
    checkpoint: Checkpoint,
    publish: ProgressCallback,
    commit_fence: CommitFence,
) -> LayeredState:
    commit = _commit(session, branch, run)
    entries = entries_of_kinds(
        session,
        commit,
        ("tabular_ontology_mapping",),
        columns=("change_type", "resource_id"),
    )
    mapping_ids = [resource_id for change_type, resource_id in entries if change_type != "deleted"]
    refuse_mapping_on_working_table(session, branch, mapping_ids)
    missing = uncovered_tables(session)
    if missing:
        # Without the registry triggers, facts on untouched Main rows would
        # reach Main instead of being left behind.
        raise ValueError(
            "the layered merge needs the foreign-target registry triggers on: "
            + ", ".join(sorted(missing))
        )
    watermark = readiness_watermark(session)
    resolution_check, graph_revisions = plan_graph_revisions(session, branch)
    checks, conflicts, _publish = prepare_merge_readiness(
        session,
        branch=branch,
        run=run,
        check_branch=branch_checks_with_conflicts,
        extra_checks=lambda session, branch: [
            ledger_parity_check(session, branch),
            foreign_facts_check(session, branch),
            foreign_link_targets_check(session, branch, include_details=False),
            inbound_link_check(
                session, branch, deleted_entity_ids(session, branch.id), include_details=False
            ),
            resolution_check,
            serving_citation_check(session, branch),
            decision_conflict_check(session, branch),
            *branch_overlap_checks(session, branch, commit=commit, include_details=False),
        ],
        checkpoint=checkpoint,
        publish_progress=publish,
        commit_fence=commit_fence,
    )
    # Every reason a resolution contract cannot be promoted fails the merge
    # here, before any batch; the flip reads the contracts again.
    branch_resolution_contracts(session, branch=branch, actor_id=run.requested_by)
    # A committed resource identical to one already in Main is work already
    # done; like any other resource that does not merge, it is residual.
    skipped = sorted(
        {
            (conflict.resource_kind, conflict.resource_id)
            for conflict in conflicts
            if conflict.auto_skippable
        },
        key=lambda key: (key[0], str(key[1])),
    )
    branch.status = "merging"
    session.add(branch)
    residual = create_residual_branch(
        session,
        branch=branch,
        name=f"{branch.name} (merge residual {run.id})",
        description=f"Rows of {branch.name} that merge run {run.id} did not promote.",
        created_by=run.requested_by,
    )
    state = LayeredState(
        residual_branch_id=residual.id,
        skipped=skipped,
        readiness_xid=watermark,
        graph_revisions=graph_revisions,
    )
    run.report = {**(run.report or {}), "checks": checks}
    save_state(session, run, state)
    return state


def _adopt_unfinished(
    session: Session,
    branch: ProjectBranch,
    run: ProjectBranchMergeRun,
    commit_batch: Callable[[], None],
    progress: LayeredProgress,
) -> LayeredState | None:
    """Continue the pre-flip work an earlier run of this branch left applied.

    That run failed without handing back the branch; this run takes over its
    residual branch and stages, and the earlier run no longer owns them. An
    earlier run that stopped while handing the branch back is restored first,
    and this run plans afresh.
    """

    found = unfinished_state(session, branch.id)
    if found is None or found[0].id == run.id or branch.merged_at is not None:
        return None
    previous, state = found
    if state.restoring:
        restore_unfinished_merge(session, previous, commit_batch, progress=progress)
        commit_batch()
        return None
    previous_report = previous.report or {}
    run.report = {
        **(run.report or {}),
        "checks": previous_report.get("checks"),
        "commit_id": previous_report.get("commit_id"),
    }
    save_state(session, run, state)
    previous.report = {
        **previous_report,
        "layered": {**state.as_json(), "restored": True, "adopted_by": str(run.id)},
    }
    session.add(previous)
    return state


def _commit(
    session: Session, branch: ProjectBranch, run: ProjectBranchMergeRun
) -> ProjectBranchCommit:
    try:
        commit_id = uuid.UUID(str((run.report or {}).get("commit_id")))
    except (TypeError, ValueError) as exc:
        raise ValueError("merge run is missing its committed branch snapshot") from exc
    commit = session.get(ProjectBranchCommit, commit_id)
    if commit is None or commit.branch_id != branch.id:
        raise ValueError("the committed branch snapshot no longer exists")
    return commit


def needs_restore(run: ProjectBranchMergeRun) -> bool:
    """Whether ``run`` left pre-flip work applied that a restore must undo."""

    state = load_state(run)
    return state is not None and not state.restored and "flip" not in state.done


def restore_unfinished_merge(
    session: Session,
    run: ProjectBranchMergeRun,
    commit_batch: Callable[[], None] | None = None,
    *,
    progress: LayeredProgress | None = None,
) -> bool:
    """Hand back a branch whose layered merge stopped before the flip.

    Called when a merge run is cancelled or fails. Returns whether pre-flip
    work was undone. A flipped merge is final: its branch is a member. With
    ``commit_batch`` every restore batch commits with its progress in the run
    report, so a restore that stops resumes where it was; without it the
    whole restore is one transaction. ``progress`` publishes each committed
    batch, so its stage timings name the restore step and table.
    """

    state = load_state(run)
    if state is None or state.restored or "flip" in state.done:
        return False
    branch = session.get(ProjectBranch, run.branch_id)
    if branch is None or branch.merged_at is not None:
        return False
    commit_id = (run.report or {}).get("commit_id")
    commit = session.get(ProjectBranchCommit, uuid.UUID(str(commit_id))) if commit_id else None

    def step(current: LayeredState) -> None:
        save_state(session, run, current)
        if commit_batch is not None:
            commit_batch()

    restore_preflip(
        session,
        branch_id=branch.id,
        commit=commit,
        state=state,
        run=run,
        step=step,
        done=progress.done if progress is not None and commit_batch is not None else None,
    )
    save_state(session, run, state)
    return True


__all__ = [
    "execute_layered_merge",
    "needs_restore",
    "restore_unfinished_merge",
]
