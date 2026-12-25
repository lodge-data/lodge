"""Fenced terminal writes for project-branch merge workers."""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session

from backend.core.runtime import FAILURE_ERROR, RunLeaseLost, cancel_run, complete_run, fail_run
from backend.models.project_branches import ProjectBranchMergeRun
from backend.modules.project_branches.branch_run_claim import branch_run_write_scope
from backend.modules.project_branches.branch_run_release import release_branch_after_run
from backend.modules.project_branches.branch_runs import branch_commit_fence
from backend.modules.project_branches.merge_verification import (
    DIFFERENCES,
    STAGE_WITH_DIFFERENCES,
)
from backend.modules.project_branches.purge import ProgressCallback
from backend.modules.project_branches.run_kind import BRANCH_RUN_KIND, apply_branch_run_timeouts


def complete_branch_run(
    session: Session,
    *,
    run: ProjectBranchMergeRun,
    lease_token: uuid.UUID,
    report: dict[str, Any],
    progress: dict[str, Any] | None = None,
) -> None:
    """Record success, fenced on the lease this worker was given.

    ``progress`` replaces the run's progress blob in the same fenced write, so
    the final stage timings land without another round trip.
    """

    merged = {**(run.report or {}), **report}
    verification = merged.get("verification")
    differences = isinstance(verification, dict) and verification.get("status") == DIFFERENCES
    # The merge succeeded either way; the stage says Main differs from the branch.
    stage = STAGE_WITH_DIFFERENCES if differences else "completed"
    values: dict[str, Any] = {"stage": stage, "report": merged}
    if progress is not None:
        values["progress"] = progress
    with branch_run_write_scope(run):
        complete_run(
            session,
            BRANCH_RUN_KIND,
            run.id,
            lease_token=lease_token,
            status="succeeded",
            values=values,
        )
        release_branch_after_run(session, run, succeeded=True)
        session.commit()
    session.refresh(run)


def fail_branch_run(
    session: Session,
    *,
    run: ProjectBranchMergeRun,
    lease_token: uuid.UUID,
    message: str,
    failure_kind: str = FAILURE_ERROR,
    publish_progress: ProgressCallback = None,
) -> None:
    """Record failure or cancellation, fenced, and hand the branch back.

    ``publish_progress`` receives each committed restore batch, so the time a
    layered merge's hand-back takes lands in the run's stage timings.
    """

    with branch_run_write_scope(run):
        _restore_in_batches(session, run, lease_token, publish_progress)
        if run.cancel_requested:
            cancel_run(
                session,
                BRANCH_RUN_KIND,
                run.id,
                lease_token=lease_token,
                status="cancelled",
                values={"stage": "cancelled", "error": None},
            )
        else:
            fail_run(
                session,
                BRANCH_RUN_KIND,
                run.id,
                lease_token=lease_token,
                error=message,
                failure_kind=failure_kind,
                values={"stage": "failed"},
            )
        release_branch_after_run(session, run, succeeded=False)
        session.commit()
    session.refresh(run)


def _restore_in_batches(
    session: Session,
    run: ProjectBranchMergeRun,
    lease_token: uuid.UUID,
    publish_progress: ProgressCallback = None,
) -> None:
    """Undo a layered merge's pre-flip work before the terminal write.

    The residual can hold millions of rows; each restore batch commits under
    the run lease with its progress, so the terminal transaction that follows
    only flips statuses. If the lease is lost midway, the committed progress
    lets the next owner of the run, or the next merge of the branch, finish it.
    """

    from backend.modules.project_branches.merge_layered import (
        needs_restore,
        restore_unfinished_merge,
    )
    from backend.modules.project_branches.merge_layered_progress import LayeredProgress

    if run.action != "merge" or not needs_restore(run):
        return
    fence = branch_commit_fence(run.id, lease_token)

    def commit_batch() -> None:
        fence(session)
        session.commit()
        apply_branch_run_timeouts(session)

    progress = LayeredProgress(publish_progress, int(run.work_units_done or 0))
    restore_unfinished_merge(session, run, commit_batch, progress=progress)
    commit_batch()


__all__ = ["RunLeaseLost", "complete_branch_run", "fail_branch_run"]
