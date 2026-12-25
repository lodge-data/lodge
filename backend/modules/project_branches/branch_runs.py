"""Enqueue and cancellation state changes for durable branch jobs."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Mapping

from sqlmodel import Session, col, select

from backend.core.ontology.branch_write_fence import exclude_branch_writers
from backend.core.runtime import lock_run_for_commit
from backend.models.base import utcnow
from backend.models.project_branches import (
    BRANCH_RUN_STATUSES,
    ProjectBranch,
    ProjectBranchCommit,
    ProjectBranchMergeRun,
)
from backend.modules.project_branches.merge_entries import (
    ACKNOWLEDGE_OVERLAPS,
    ACKNOWLEDGE_TYPE_DEPENDENTS,
)
from backend.modules.project_branches.run_kind import BRANCH_RUN_KIND
from backend.modules.project_branches.stage_state import uncommitted_changes, uncommitted_detail

_ACTIVE_RUN_STATUSES = frozenset(BRANCH_RUN_STATUSES.active)

CommitFence = Callable[[Session], None]


class UncommittedChanges(ValueError):
    """A merge refused because ``count`` changes are uncommitted and not acknowledged."""

    def __init__(self, count: int) -> None:
        super().__init__(
            f"{uncommitted_detail(count)}. To merge only the commit and leave them "
            f"on the branch, where they stay recoverable, pass leave_uncommitted={count}"
        )
        self.count = count


def branch_commit_fence(
    run_id: uuid.UUID,
    lease_token: uuid.UUID,
) -> CommitFence:
    """Return the run-row fence every intermediate output commit must take."""

    def fence(session: Session) -> None:
        lock_run_for_commit(session, BRANCH_RUN_KIND, run_id, lease_token)

    return fence


def enqueue_branch_run(
    session: Session,
    *,
    branch: ProjectBranch,
    action: str,
    actor_id: uuid.UUID | None,
    confirm_committed: bool = False,
    message: str | None = None,
    change_ids: list[uuid.UUID] | None = None,
    expected_commit_id: uuid.UUID | None = None,
    resolutions: dict[uuid.UUID, dict[str, str]] | None = None,
    merge_mode: str | None = None,
    requested_via: Mapping[str, object] | None = None,
    leave_uncommitted: int | None = None,
    acknowledge_type_dependents: bool = False,
    acknowledge_overlaps: bool = False,
) -> ProjectBranchMergeRun:
    """Queue one branch job, or return the active job of the same action.

    ``requested_via`` names the API key behind the request; it is stored on the
    run and copied into the merge's audit rows (see :func:`requested_via_audit`).

    A merge carries commits only. While changes are uncommitted it is refused
    unless ``leave_uncommitted`` names exactly how many it leaves out: an
    explicit decision, recorded on the run, never a default.

    ``acknowledge_type_dependents`` records that the requester has seen the
    other projects that use an entity type the merge deprecates or deletes;
    without it the merge refuses such a type and lists them.

    ``recover_leftovers`` reopens what a merged branch's merge left out
    (``merge_leftovers.recover_merge_leftovers``). The merged branch keeps its
    status: it is read-only already, and nothing about it changes.
    """
    if action not in {
        "merge",
        "delete",
        "stage",
        "unstage",
        "commit",
        "revert",
        "rebase",
        "recover_leftovers",
    }:
        raise ValueError("unsupported branch action")
    selection: dict[str, object] = {}
    if action in {"revert", "rebase"}:
        from backend.modules.project_branches.branch_revert_bulk import MAX_REVERT_CHANGES

        if (
            not change_ids
            or len(change_ids) > MAX_REVERT_CHANGES
            or len(set(change_ids)) != len(change_ids)
            or expected_commit_id is None
        ):
            raise ValueError(f"{action} requires distinct change IDs and the reviewed commit ID")
        selection = {
            "change_ids": sorted(map(str, change_ids)),
            "expected_commit_id": str(expected_commit_id),
        }
    elif change_ids is not None or expected_commit_id is not None:
        raise ValueError("a selection is only supported for revert or rebase")
    if action == "rebase":
        from backend.modules.project_branches.branch_rebase_bulk import validate_rebase_resolutions

        choices = resolutions or {}
        validate_rebase_resolutions(change_ids or [], choices)
        selection["resolutions"] = {str(key): value for key, value in choices.items()}
    elif resolutions is not None:
        raise ValueError("resolutions are only supported for rebase")
    # Every merge is layered; ``merge_mode`` is accepted from older callers and ignored.
    del merge_mode
    # Serialize enqueue even when no run exists yet. Locking only an existing
    # run leaves two concurrent first requests free to create competing jobs.
    # Writers in flight finish first and later ones are refused once the status
    # changes, so the run reads a branch nothing writes to. Taken before the
    # row lock, in the order every writer takes them.
    exclude_branch_writers(session, branch.id)
    session.exec(select(ProjectBranch).where(ProjectBranch.id == branch.id).with_for_update()).one()
    session.refresh(branch)
    existing = session.exec(
        select(ProjectBranchMergeRun)
        .where(
            ProjectBranchMergeRun.branch_id == branch.id,
            col(ProjectBranchMergeRun.status).in_(_ACTIVE_RUN_STATUSES),
        )
        .order_by(col(ProjectBranchMergeRun.created_at).desc())
        .limit(1)
    ).first()
    if existing is not None:
        if existing.action != action:
            raise ValueError(f"a branch {existing.action} run is already {existing.status}")
        if action in {"revert", "rebase"} and (
            any(existing.report.get(key) != value for key, value in selection.items())
            or existing.report.get("message") != (message or "").strip()
        ):
            raise ValueError(f"a different {action} selection is already running")
        return existing

    if action == "recover_leftovers":
        from backend.modules.project_branches.merge_leftovers import recoverable_residual

        # Refuses at once when there is nothing to recover; the run checks
        # again under its locks.
        recoverable_residual(session, branch)
    if action in {"stage", "unstage", "commit", "revert", "rebase"} and branch.status != "active":
        raise ValueError("only an active branch can be prepared")
    if action in {"commit", "revert", "rebase"} and (
        not message or not message.strip() or len(message) > 512
    ):
        raise ValueError("a commit message of 1 to 512 characters is required")
    if action == "merge" and branch.status not in {"active", "merging"}:
        raise ValueError("only an active branch or an interrupted merge can be merged")

    commit = session.exec(
        select(ProjectBranchCommit)
        .where(ProjectBranchCommit.branch_id == branch.id)
        .order_by(col(ProjectBranchCommit.seq).desc())
        .limit(1)
    ).first()
    if action == "merge" and commit is None:
        raise ValueError("commit staged changes before merging")
    left_out = 0
    if action == "merge" and branch.merged_at is None:
        # Readiness re-checks this under the run; refusing here answers at once.
        interrupted = _interrupted_merge(session, branch)
        if interrupted is not None:
            # Part of the branch is still hidden, so its uncommitted work cannot be
            # counted. It took no writes since that merge was requested: the choice
            # made then still names the same changes.
            left_out = int((interrupted.report or {}).get("leave_uncommitted") or 0)
        else:
            left_out, _ = uncommitted_changes(session, branch.id, example_limit=0)
            if left_out and leave_uncommitted != left_out:
                raise UncommittedChanges(left_out)
    if action in {"revert", "rebase"} and (commit is None or commit.id != expected_commit_id):
        raise ValueError("the branch commit changed; review the latest commit before recovery")
    if action == "delete" and not confirm_committed:
        uncommitted = (
            0 if commit is not None else uncommitted_changes(session, branch.id, example_limit=0)[0]
        )
        if commit is not None or uncommitted:
            work = (
                "committed work" if commit is not None else f"{uncommitted:,} uncommitted change(s)"
            )
            raise ValueError(
                f"this branch has {work}; deletion is recoverable, but the operator "
                "must explicitly confirm deleting it (confirm_committed)"
            )
    retrying_quarantined_delete = action == "delete" and branch.status == "deleting"
    retrying_merge_cleanup = action == "merge" and branch.merged_at is not None
    retained_report = {}
    if retrying_merge_cleanup:
        # The flip committed but the run did not finish; the retry returns
        # the merged run's report.
        previous = session.exec(
            select(ProjectBranchMergeRun)
            .where(
                ProjectBranchMergeRun.branch_id == branch.id,
                ProjectBranchMergeRun.action == "merge",
            )
            .order_by(col(ProjectBranchMergeRun.created_at).desc())
            .limit(1)
        ).first()
        if previous is not None:
            retained_report = dict(previous.report or {})
            # The retry records its own requester, not the attempt it resumes.
            retained_report.pop("requested_via", None)
    if action == "delete" and branch.status not in {"active", "merged", "deleting"}:
        raise ValueError("only an active or quarantined deleting branch can be deleted")

    now = utcnow()
    run = ProjectBranchMergeRun(
        tenant_id=branch.tenant_id,
        project_id=branch.project_id,
        branch_id=branch.id,
        action=action,
        requested_by=actor_id,
        progress={"completed": 0, "total": 0},
        report={
            **retained_report,
            **selection,
            "previous_branch_status": branch.status,
            **(
                {"message": message.strip()}
                if action in {"commit", "revert", "rebase"} and message
                else {}
            ),
            **({"commit_id": str(commit.id)} if action == "merge" and commit is not None else {}),
            **({"retain_source": True} if action == "merge" else {}),
            **({"leave_uncommitted": left_out} if left_out else {}),
            **(
                {ACKNOWLEDGE_TYPE_DEPENDENTS: True}
                if action == "merge" and acknowledge_type_dependents
                else {}
            ),
            **({ACKNOWLEDGE_OVERLAPS: True} if action == "merge" and acknowledge_overlaps else {}),
            **({"cleanup_retry": True} if retrying_merge_cleanup else {}),
            **({"quarantine_retry": True} if retrying_quarantined_delete else {}),
            **({"requested_via": dict(requested_via)} if requested_via else {}),
        },
        deadline_at=BRANCH_RUN_KIND.deadline_from(now),
        last_dispatched_at=now,
        dispatch_expires_at=now + BRANCH_RUN_KIND.dispatch_ttl,
        dispatch_count=1,
    )
    if action != "recover_leftovers":
        branch.status = "deleting" if action == "delete" else "merging"
        session.add(branch)
    session.add(run)
    session.flush()
    return run


def _interrupted_merge(session: Session, branch: ProjectBranch) -> ProjectBranchMergeRun | None:
    """The merge that stopped before its branch was handed back, if there is one."""

    if branch.status != "merging":
        return None
    from backend.modules.project_branches.merge_layered import needs_restore

    previous = session.exec(
        select(ProjectBranchMergeRun)
        .where(
            ProjectBranchMergeRun.branch_id == branch.id,
            ProjectBranchMergeRun.action == "merge",
        )
        .order_by(col(ProjectBranchMergeRun.created_at).desc())
        .limit(1)
    ).first()
    return previous if previous is not None and needs_restore(previous) else None


def requested_via_audit(run: ProjectBranchMergeRun) -> dict[str, object]:
    """Audit metadata naming the API key behind ``run``; empty for a UI or agent run.

    Merged into the provenance operations and domain events a merge writes, so
    the activity trail names the key as well as ``requested_by``, its user.
    """

    requested_via = (run.report or {}).get("requested_via")
    return {"requested_via": requested_via} if isinstance(requested_via, dict) else {}


def request_branch_run_cancel(
    session: Session,
    *,
    run: ProjectBranchMergeRun,
) -> ProjectBranchMergeRun:
    if run.status not in _ACTIVE_RUN_STATUSES:
        return run
    run.cancel_requested = True
    from backend.modules.project_branches.merge_layered import needs_restore

    if run.lease_token is None and run.action == "merge" and needs_restore(run):
        # A layered merge stopped with pre-flip work applied. Handing the
        # branch back can move millions of rows, which a worker does in
        # committed batches; the run stays queued so one claims it, sees the
        # cancel and restores.
        run.stage = "cancelling"
    elif run.lease_token is None:
        run.status = "cancelled"
        run.stage = "cancelled"
        run.completed_at = utcnow()
        branch = session.get(ProjectBranch, run.branch_id)
        quarantined_retry = bool(
            (run.report or {}).get("quarantine_retry") or (run.report or {}).get("cleanup_retry")
        )
        if (
            branch is not None
            and branch.status in {"merging", "deleting"}
            and not quarantined_retry
        ):
            branch.status = str((run.report or {}).get("previous_branch_status", "active"))
            session.add(branch)
    else:
        run.stage = "cancelling"
    session.add(run)
    session.flush()
    return run


__all__ = [
    "CommitFence",
    "branch_commit_fence",
    "enqueue_branch_run",
    "request_branch_run_cancel",
    "requested_via_audit",
]
