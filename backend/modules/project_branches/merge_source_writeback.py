"""The last stage of a merge: write the branch's source-backed edits to their sources.

Runs once Main shows the merge, and again when a retried run finds a merged
branch whose write-back did not finish (``merge.py``). The outcome counts are
kept in the run report under ``source_writeback``.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session

from backend.models.project_branches import ProjectBranch, ProjectBranchMergeRun
from backend.modules.ontology.source_writeback.merge_writeback import write_back_merged_edits
from backend.modules.project_branches.branch_runs import CommitFence
from backend.modules.project_branches.purge import Checkpoint

REPORT_KEY = "source_writeback"
DONE = "done"
PENDING = "pending"


def _residual(run: ProjectBranchMergeRun) -> uuid.UUID | None:
    value = ((run.report or {}).get("membership") or {}).get("residual_branch_id")
    return uuid.UUID(str(value)) if value else None


def needs_source_writeback(run: ProjectBranchMergeRun) -> bool:
    """Whether the merge's flip asked for a write-back that has not finished.

    Merges flipped before merge-time write-back existed have no such entry
    and are left as they were.
    """
    return ((run.report or {}).get(REPORT_KEY) or {}).get("status") == PENDING


def write_back_after_merge(
    session: Session,
    *,
    branch: ProjectBranch,
    run: ProjectBranchMergeRun,
    checkpoint: Checkpoint,
    commit_fence: CommitFence,
) -> dict[str, Any]:
    """Write the merged branch's edits; the run report with the outcome."""

    def commit() -> None:
        commit_fence(session)
        session.commit()

    counts = write_back_merged_edits(
        session,
        project_id=branch.project_id,
        branch_id=branch.id,
        residual_branch_id=_residual(run),
        resolved_by=run.requested_by,
        checkpoint=checkpoint,
        commit=commit,
    )
    session.refresh(run)
    run.report = {**(run.report or {}), REPORT_KEY: {"status": DONE, **counts}}
    session.add(run)
    commit()
    return dict(run.report)


__all__ = ["needs_source_writeback", "write_back_after_merge"]
