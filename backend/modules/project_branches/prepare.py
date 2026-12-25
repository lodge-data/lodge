"""Cancellable branch-wide staging and atomic, memory-bounded commits."""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session, col, select

from backend.models.project_branches import (
    ProjectBranch,
    ProjectBranchChange,
    ProjectBranchMergeRun,
)
from backend.modules.project_branches.branch_commit_bulk import commit_staged_changes
from backend.modules.project_branches.branch_runs import CommitFence
from backend.modules.project_branches.purge import Checkpoint, ProgressCallback
from backend.modules.project_branches.stage_state import count_stage_flips, stage_all, unstage_all


def prepare_branch(
    session: Session,
    *,
    branch: ProjectBranch,
    run: ProjectBranchMergeRun,
    publish_progress: ProgressCallback,
    checkpoint: Checkpoint,
    commit_fence: CommitFence,
) -> dict[str, Any]:
    if (run.report or {}).get("preparation_completed"):
        return run.report
    if publish_progress and run.action in {"commit", "revert", "rebase"}:
        # Atomic attempts roll back their work, but the lifecycle retains its
        # work counter across claims. Count the new attempt above that baseline
        # so real progress immediately clears a stale-health warning. Durable
        # staging already resumes its counter and must not receive this offset.
        previous_work = run.work_units_done
        publisher = publish_progress

        def publish_attempt(stage: str, done: int, total: int, records: int) -> None:
            publisher(stage, done, total, previous_work + records)

        publish_progress = publish_attempt
    if checkpoint:
        checkpoint()
    if run.action == "rebase":
        from backend.modules.project_branches.branch_rebase_bulk import rebase_selected_changes

        result = rebase_selected_changes(
            session,
            branch=branch,
            expected_commit_id=uuid.UUID(run.report["expected_commit_id"]),
            change_ids=[uuid.UUID(value) for value in run.report["change_ids"]],
            resolutions={uuid.UUID(key): value for key, value in run.report["resolutions"].items()},
            actor_id=run.requested_by,
            checkpoint=checkpoint or (lambda: None),
            progress=lambda stage, done: (
                publish_progress(stage, done, len(run.report["change_ids"]), done)
                if publish_progress
                else None
            ),
        )
    elif run.action == "revert":
        from backend.modules.project_branches.branch_revert_bulk import revert_selected_changes

        result = revert_selected_changes(
            session,
            branch=branch,
            expected_commit_id=uuid.UUID(run.report["expected_commit_id"]),
            change_ids=[uuid.UUID(value) for value in run.report["change_ids"]],
            actor_id=run.requested_by,
            message=run.report["message"],
            checkpoint=checkpoint or (lambda: None),
            progress=lambda stage, done: (
                publish_progress(stage, done, 0, done) if publish_progress else None
            ),
        )
    elif run.action == "commit":
        # The durable status already blocks writers. Do not hold a branch row
        # lock while later taking the run fence: terminalization locks run first.
        commit = commit_staged_changes(
            session,
            branch=branch,
            actor_id=run.requested_by,
            message=str(run.report["message"]),
            preparing=True,
            checkpoint=checkpoint,
            progress=(
                None
                if publish_progress is None
                else lambda stage, done: publish_progress(stage, done, 0, done)
            ),
        )
        result = {"action": "commit", "commit_id": str(commit.id)}
    else:
        staged = run.action == "stage"
        if staged:
            missing_version = session.exec(
                select(ProjectBranchChange.display_name)
                .where(
                    ProjectBranchChange.branch_id == branch.id,
                    col(ProjectBranchChange.after_fingerprint).is_(None),
                    col(ProjectBranchChange.committed_fingerprint).is_not(None),
                )
                .limit(1)
            ).first()
            if missing_version is not None:
                raise ValueError(f"Cannot stage {missing_version}: current version is missing")
        # One branch write, whatever the ledger's size (``stage_state``); the
        # count of changes that flip is a read. Writers are fenced while the
        # run owns the branch, and the run's fence comes before any row lock.
        session.refresh(branch, ["stage_epoch", "stage_watermark", "stage_all_at"])
        done = count_stage_flips(session, branch, staged=staged)
        if staged:
            stage_all(session, branch, lock=False)
        else:
            unstage_all(session, branch, lock=False)
        if publish_progress:
            publish_progress("staging" if staged else "unstaging", done, 0, done)
        result = {"action": run.action, "prepared_count": done}
    if checkpoint:
        checkpoint()
    run.report = {**run.report, **result, "preparation_completed": True}
    session.add(run)
    session.add(branch)
    commit_fence(session)
    session.commit()
    return run.report
