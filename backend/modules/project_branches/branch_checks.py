"""Public project-branch readiness checks.

The regular and graph-scale implementations are separated so the common API
stays small while each execution path remains independently testable.
"""

from __future__ import annotations

from typing import Any

from sqlmodel import Session

from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.project_branches import ProjectBranch
from backend.modules.project_branches.branch_checks_regular import branch_checks_in_scope
from backend.modules.project_branches.branch_conflicts import BranchConflict
from backend.modules.project_branches.branch_resource_integrity import NAMED_MODELS
from backend.modules.project_branches.branches import (
    commit_entry_counts,
    count_branch_changes_capped,
    latest_branch_commit,
)

INLINE_BRANCH_CHECKS_MAX_ROWS = 5_000


def branch_checks(session: Session, branch: ProjectBranch) -> dict[str, Any]:
    with project_branch_scope(branch.id):
        return branch_checks_in_scope(session, branch)[0]


def bounded_branch_checks(session: Session, branch: ProjectBranch) -> dict[str, Any]:
    """Return full checks unless the advisory read exceeds its strict bound."""

    with project_branch_scope(branch.id):
        total_probe = count_branch_changes_capped(
            session, branch, cap=INLINE_BRANCH_CHECKS_MAX_ROWS
        )
        commit = latest_branch_commit(session, branch)
        committed_count = (
            commit_entry_counts(session, [commit]).get(commit.id, 0) if commit is not None else 0
        )
        if max(total_probe, committed_count) <= INLINE_BRANCH_CHECKS_MAX_ROWS:
            return branch_checks_in_scope(session, branch)[0]
        return {
            "ready": False,
            "commit_id": str(commit.id) if commit is not None else None,
            "committed_count": committed_count,
            "staged_count": 0,
            "untracked_count": 0,
            "modified_count": 0,
            "checks": [
                {
                    "name": "inline_checks_deferred",
                    "status": "failed",
                    "detail": (
                        "This branch is too large for inline review checks. Stage, commit, and "
                        "merge normally; the merge worker computes the full readiness verdict."
                    ),
                }
            ],
            "conflict_summary": {"total": 0, "auto_skippable": 0, "by_reason": {}},
        }


def branch_checks_with_conflicts(
    session: Session,
    branch: ProjectBranch,
    *,
    checkpoint: Any = None,
    publish_progress: Any = None,
    include_absent_deletion_conflicts: bool = True,
) -> tuple[dict[str, Any], list[BranchConflict]]:
    """Return the readiness verdict and its addressable conflicts in one pass."""

    with project_branch_scope(branch.id):
        return branch_checks_in_scope(
            session,
            branch,
            checkpoint=checkpoint,
            publish_progress=publish_progress,
            include_absent_deletion_conflicts=include_absent_deletion_conflicts,
        )


def branch_conflicts(session: Session, branch: ProjectBranch) -> list[BranchConflict]:
    return branch_checks_with_conflicts(session, branch)[1]


__all__ = ["NAMED_MODELS", "branch_checks", "branch_checks_with_conflicts", "branch_conflicts"]
