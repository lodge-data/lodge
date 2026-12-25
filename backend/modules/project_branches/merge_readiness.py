"""Worker readiness, durable failure reporting and monotonic phase progress."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from sqlmodel import Session

from backend.models.project_branches import ProjectBranch, ProjectBranchMergeRun
from backend.modules.project_branches.branch_checks_global import archived_check
from backend.modules.project_branches.branch_conflicts import BranchConflict
from backend.modules.project_branches.branch_overlap_checks import OVERLAP_CHECK_NAMES
from backend.modules.project_branches.branch_runs import CommitFence
from backend.modules.project_branches.discard import summarize_unsettled_archived_entity_overlays
from backend.modules.project_branches.merge_entries import ACKNOWLEDGE_OVERLAPS
from backend.modules.project_branches.purge import Checkpoint, ProgressCallback
from backend.modules.project_branches.readiness_store import stored_branch_checks


def prepare_merge_readiness(
    session: Session,
    *,
    branch: ProjectBranch,
    run: ProjectBranchMergeRun,
    check_branch: Callable[..., tuple[dict[str, Any], list[BranchConflict]]],
    checkpoint: Checkpoint,
    publish_progress: ProgressCallback,
    commit_fence: CommitFence,
    extra_checks: Callable[[Session, ProjectBranch], list[dict[str, Any]]] | None = None,
) -> tuple[dict[str, Any], list[BranchConflict], ProgressCallback]:
    """The merge's readiness verdict, from the stored one when it can be re-checked.

    ``check_branch`` is the full check; ``stored_branch_checks`` runs it only
    when no stored verdict of the branch can be re-checked by delta.
    ``extra_checks`` run every time, after it.
    """

    checked_records = 0
    publisher = publish_progress

    def publish_checks(stage: str, completed: int, total: int, records: int) -> None:
        nonlocal checked_records
        checked_records = records
        if publisher is not None:
            publisher(stage, completed, total, records)

    checks, conflicts = stored_branch_checks(
        session,
        branch,
        full_check=check_branch,
        checkpoint=checkpoint,
        include_absent_deletion_conflicts=False,
        publish_progress=publish_checks if publisher is not None else None,
    )
    if extra_checks is not None:
        extra = extra_checks(session, branch)
        checks = {
            **checks,
            "checks": [*checks.get("checks", []), *extra],
            "ready": bool(checks.get("ready"))
            and all(item["status"] == "passed" for item in extra),
        }

    if run.action == "merge":
        checks = acknowledge_left_out(
            session, branch, checks, (run.report or {}).get("leave_uncommitted")
        )
        checks = acknowledge_branch_overlaps(
            checks, bool((run.report or {}).get(ACKNOWLEDGE_OVERLAPS))
        )

    def publish_after_checks(stage: str, done: int, total: int, records: int) -> None:
        if publisher is not None:
            publisher(stage, done, total, checked_records + records)

    publish_progress = publish_after_checks if publisher is not None else None
    if run.action == "merge" and not checks["ready"]:
        # The readiness work ran in this transaction. If it is rolled back with
        # the failure, the terminalizer can only preserve a generic error and
        # the operator has to pay for the whole check pass again to learn why.
        # Persist the complete verdict under the run lease before raising; no
        # branch resource has been promoted at this point.
        run.report = {**(run.report or {}), "checks": checks}
        session.add(run)
        commit_fence(session)
        session.commit()
        failed = [check for check in checks.get("checks", []) if check.get("status") == "failed"]
        detail = ", ".join(str(check["name"]) for check in failed) or "unknown readiness check"
        # A check that marks itself ``explain`` names exactly what a person must resolve.
        explained = " ".join(str(check["detail"]) for check in failed if check.get("explain"))
        raise ValueError(
            f"branch checks failed: {detail}" + (f". {explained}" if explained else "")
        )

    return checks, conflicts, publish_progress


def acknowledge_left_out(
    session: Session, branch: ProjectBranch, checks: dict[str, Any], acknowledged: int | None
) -> dict[str, Any]:
    """Pass checks about drafts the operator explicitly chose to leave behind.

    A merge carries commits only. Leaving uncommitted changes on the branch is
    allowed only as an explicit decision about that exact count; a different
    count (work written since) still fails.
    """

    items = checks.get("checks", [])
    pending = next((item for item in items if item["name"] == "all_changes_committed"), None)
    if pending is None or pending["status"] == "passed" or not acknowledged:
        return checks
    if pending.get("count") != acknowledged:
        return checks
    passed = {
        **pending,
        "status": "passed",
        "detail": (
            f"{acknowledged:,} uncommitted change(s) left out of this merge, as requested; "
            "they stay on the branch and can be recovered"
        ),
    }
    replacements = {pending["name"]: passed}
    if any(
        item["name"] == "archived_entity_overlays" and item["status"] == "failed" for item in items
    ):
        count, examples = summarize_unsettled_archived_entity_overlays(
            session, branch=branch, retaining_uncommitted=True
        )
        archives = archived_check(count, examples)
        if not count:
            archives["detail"] = "Archived entity drafts stay with the recoverable changes"
        replacements["archived_entity_overlays"] = archives
    updated = [replacements.get(item["name"], item) for item in items]
    return {
        **checks,
        "checks": updated,
        "ready": all(item["status"] == "passed" for item in updated),
    }


def acknowledge_branch_overlaps(
    checks: dict[str, Any], acknowledged: bool
) -> dict[str, Any]:
    """Pass structural overlap checks when the operator explicitly acknowledged them."""

    if not acknowledged:
        return checks
    items = checks.get("checks", [])
    updated = [
        {
            **item,
            "status": "passed",
            "acknowledged": True,
            "detail": f"{item['detail']} (acknowledged by operator)",
        }
        if item.get("name") in OVERLAP_CHECK_NAMES and item.get("status") == "failed"
        else item
        for item in items
    ]
    return {
        **checks,
        "checks": updated,
        "ready": all(item["status"] == "passed" for item in updated),
    }
