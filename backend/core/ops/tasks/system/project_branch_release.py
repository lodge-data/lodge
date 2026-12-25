"""Reconcile branch state after the run that was holding it is over.

Branch runs no longer have a recovery sweep of their own. The explicit
``ADOPTED_RUN_KINDS`` tuple gives them to the scheduler's run dispatch sweep, which fails,
flags, and reclaims them on the same implementation as every other adopter.

What the shared sweep cannot do is the part that is specific to this
lifecycle: a branch run does not only own itself, it holds its *branch* for
the duration. ``project_branches.status`` sits at ``merging`` or ``deleting``
while a run is in flight, and every route out of a branch is gated on that
status -- no merge, no switch, no cancel. When recovery force-fails a run for
exceeding its deadline or running out of attempts, it correctly terminalizes
the run and correctly knows nothing about the branch. This closes that gap,
and it is the safety net for every other way a run can end without reaching
its own handler.

The rule turns on both operation and terminal outcome. Promotion commits
partway through a merge, but the branch is not complete until cleanup also
succeeds. A failed post-promotion merge remains ``merging`` for a cleanup-only
retry. A failed merge that never promoted can return to ``active``. A failed
delete remains ``deleting`` because its process may still be returning from an
irreversible storage call.
"""

from __future__ import annotations

import logging

from sqlmodel import Session, col, select

from backend.models.project_branches import ProjectBranch, ProjectBranchMergeRun
from backend.modules.project_branches.branches import ACTIVE_RUN_STATUSES

logger = logging.getLogger(__name__)

#: Branch statuses that mean "a run is holding this".
HELD_BRANCH_STATUSES: tuple[str, ...] = ("merging", "deleting")


def run_scheduled_project_branch_release(session: Session) -> int:
    """Release every branch whose holding run has finished. Returns the count."""

    held = list(
        session.exec(
            select(ProjectBranch).where(col(ProjectBranch.status).in_(HELD_BRANCH_STATUSES))
        ).all()
    )
    if not held:
        return 0

    still_held = set(
        session.exec(
            select(col(ProjectBranchMergeRun.branch_id))
            .where(col(ProjectBranchMergeRun.branch_id).in_([branch.id for branch in held]))
            .where(col(ProjectBranchMergeRun.status).in_(ACTIVE_RUN_STATUSES))
        ).all()
    )

    released = 0
    for branch in held:
        if branch.id in still_held:
            continue
        latest_run = session.exec(
            select(ProjectBranchMergeRun)
            .where(ProjectBranchMergeRun.branch_id == branch.id)
            .order_by(col(ProjectBranchMergeRun.created_at).desc())
            .limit(1)
        ).first()
        if latest_run is None:
            continue
        if branch.status == "deleting" and branch.merged_at is None:
            # A terminal run row is not proof that its process has returned
            # from an irreversible blob/Iceberg delete. Keep the branch out of
            # circulation; a replacement delete run can resume idempotently.
            continue
        if branch.merged_at is not None and latest_run.status != "succeeded":
            # Promotion is durable but cleanup is not. Keep the branch
            # quarantined so a new merge run resumes purge without replaying
            # promotion.
            continue
        previous = branch.status
        branch.status = "merged" if branch.merged_at is not None else "active"
        session.add(branch)
        released += 1
        logger.warning(
            "project branch %s was left in %s with no active run; released to %s",
            branch.id,
            previous,
            branch.status,
        )
    if released:
        session.commit()
    return released


__all__ = ["HELD_BRANCH_STATUSES", "run_scheduled_project_branch_release"]
