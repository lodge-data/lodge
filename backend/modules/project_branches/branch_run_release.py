"""Reconcile a branch after its holding run becomes terminal."""

from __future__ import annotations

from sqlmodel import Session

from backend.models.project_branches import ProjectBranch, ProjectBranchMergeRun


def release_branch_after_run(
    session: Session,
    run: ProjectBranchMergeRun,
    *,
    succeeded: bool,
) -> bool:
    """Release safe terminal branches and quarantine partial cleanup."""

    branch = session.get(ProjectBranch, run.branch_id)
    if branch is None or branch.status not in {"merging", "deleting"}:
        return False
    if not succeeded:
        if run.action in {"stage", "unstage", "commit", "revert", "rebase"}:
            branch.status = str((run.report or {}).get("previous_branch_status", "active"))
            session.add(branch)
            return True
        if branch.status == "merging" and branch.merged_at is None:
            from backend.modules.project_branches.merge_layered import restore_unfinished_merge

            # A layered merge may have moved rows before it stopped.
            restore_unfinished_merge(session, run)
            branch.status = "active"
            session.add(branch)
            return True
        # Promotion cleanup may already be irreversible. A failed legacy delete
        # can also predate recoverable retirement, so keep either quarantined
        # for an explicit, idempotent retry.
        return False
    branch.status = "merged" if branch.merged_at is not None else "active"
    session.add(branch)
    return True


__all__ = ["release_branch_after_run"]
