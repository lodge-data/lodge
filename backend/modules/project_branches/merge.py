"""Worker-side execution of project branch runs: prepare, delete, merge and
recovering a merge's leftovers.

Every merge is a layered merge (``merge_layered``): the branch joins Main by
membership and nothing it created is rewritten (docs/architecture/project-branch-layered-main.md).
"""

from __future__ import annotations

from typing import Any

from sqlmodel import Session

from backend.core.ontology.branch_scope import project_branch_scope, selected_branch_scope
from backend.core.runtime import RunLeaseLost
from backend.models.project_branches import ProjectBranch, ProjectBranchMergeRun
from backend.modules.project_branches.branch_checks import (
    branch_checks,
    branch_checks_with_conflicts,
)
from backend.modules.project_branches.branch_run_claim import claim_branch_run
from backend.modules.project_branches.branch_run_release import release_branch_after_run
from backend.modules.project_branches.branch_runs import CommitFence, branch_commit_fence
from backend.modules.project_branches.lifecycle import archive_project_branch
from backend.modules.project_branches.merge_layered import execute_layered_merge
from backend.modules.project_branches.merge_leftovers import recover_merge_leftovers
from backend.modules.project_branches.merge_run_results import (
    complete_branch_run,
    fail_branch_run,
)
from backend.modules.project_branches.merge_source_writeback import (
    needs_source_writeback,
    write_back_after_merge,
)
from backend.modules.project_branches.merge_verification import interrupted
from backend.modules.project_branches.prepare import prepare_branch
from backend.modules.project_branches.purge import Checkpoint, ProgressCallback


class BranchRunCancelled(Exception):
    pass


def execute_branch_run(
    session: Session,
    *,
    run: ProjectBranchMergeRun,
    publish_progress: ProgressCallback = None,
    checkpoint: Checkpoint = None,
    commit_fence: CommitFence | None = None,
) -> dict[str, Any]:
    """Execute in the run's exact branch with governed Main promotion enabled."""

    token = run.lease_token
    if token is None:
        raise RunLeaseLost(f"project branch run {run.id} has no execution lease")
    fence = commit_fence or branch_commit_fence(run.id, token)
    previous = session.info.get("allow_project_branch_promotion")
    previous_model_lease = session.info.get("model_history_merge_lease")
    session.info["model_history_merge_lease"] = (run.id, token)
    session.info["allow_project_branch_promotion"] = True
    try:
        with project_branch_scope(run.branch_id):
            return _execute_branch_run_in_scope(
                session,
                run=run,
                publish_progress=publish_progress,
                checkpoint=checkpoint,
                commit_fence=fence,
            )
    finally:
        if previous_model_lease is None:
            session.info.pop("model_history_merge_lease", None)
        else:
            session.info["model_history_merge_lease"] = previous_model_lease
        if previous is None:
            session.info.pop("allow_project_branch_promotion", None)
        else:
            session.info["allow_project_branch_promotion"] = previous


def _execute_branch_run_in_scope(
    session: Session,
    *,
    run: ProjectBranchMergeRun,
    publish_progress: ProgressCallback,
    checkpoint: Checkpoint,
    commit_fence: CommitFence,
) -> dict[str, Any]:
    branch = session.get(ProjectBranch, run.branch_id)
    if branch is None:
        raise ValueError("project branch no longer exists")
    if checkpoint is not None:
        checkpoint()

    if run.action in {"stage", "unstage", "commit", "revert", "rebase"}:
        return prepare_branch(
            session,
            branch=branch,
            run=run,
            publish_progress=publish_progress,
            checkpoint=checkpoint,
            commit_fence=commit_fence,
        )
    if run.action == "merge" and branch.merged_at is not None:
        # The flip committed together with its report; a retry of the run
        # returns that report instead of merging again, after finishing the
        # source write-back the earlier attempt did not finish.
        run.report = interrupted(dict(run.report or {}))
        if not needs_source_writeback(run):
            return dict(run.report)
        return write_back_after_merge(
            session, branch=branch, run=run, checkpoint=checkpoint, commit_fence=commit_fence
        )
    if run.action == "recover_leftovers":
        return _recover_leftovers(
            session,
            branch=branch,
            run=run,
            publish_progress=publish_progress,
            checkpoint=checkpoint,
        )
    if run.action == "delete":
        return archive_project_branch(
            session,
            branch=branch,
            actor_id=run.requested_by,
            publish_progress=publish_progress,
            checkpoint=checkpoint,
        )
    return execute_layered_merge(
        session,
        branch=branch,
        run=run,
        publish_progress=publish_progress,
        checkpoint=checkpoint,
        commit_fence=commit_fence,
    )


def _recover_leftovers(
    session: Session,
    *,
    branch: ProjectBranch,
    run: ProjectBranchMergeRun,
    publish_progress: ProgressCallback,
    checkpoint: Checkpoint,
) -> dict[str, Any]:
    """Recover the merge's leftovers, publishing after every statement."""

    records = int(run.work_units_done or 0)

    def done(stage: str, rows: int) -> None:
        nonlocal records
        # A statement that wrote nothing still finished; counting it keeps a
        # recovery through many empty tables from reading as a stall.
        records += max(int(rows), 1)
        # Recovery works from Main's scope. The run row is a branch control
        # table: read or written from Main it matches nothing, and the run
        # would think itself cancelled or its lease lost.
        with selected_branch_scope(run.branch_id):
            if checkpoint is not None:
                checkpoint()
            if publish_progress is not None:
                publish_progress(f"recover_{stage}", 0, 0, records)

    return recover_merge_leftovers(
        session, branch=branch, actor_id=run.requested_by, done=done
    ).report()


__all__ = [
    "CommitFence",
    "BranchRunCancelled",
    "branch_commit_fence",
    # Re-exported: merge.py has been the import site for branch_checks since
    # before it was split out, and several callers still reach it here.
    "branch_checks",
    "branch_checks_with_conflicts",
    "claim_branch_run",
    "complete_branch_run",
    "execute_branch_run",
    "fail_branch_run",
    "release_branch_after_run",
]
