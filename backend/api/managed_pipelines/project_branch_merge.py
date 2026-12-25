"""Merge a project branch into Main (the API spelling of Check & merge), rebase
its identity resolution onto Main's, and recover what a merge left out.

Programmatic callers need the ``merge:branches`` grant on their API key.
Everything after that gate is the UI's path: the same enqueue, the same worker
readiness check, layered merge, post-merge verification and alerting. There is
no second merge implementation to drift.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel
from sqlmodel import col, select

from backend.api.auth import get_current_user
from backend.api.auth.api_key_access import (
    api_key_requested_via,
    merge_requested_via,
    require_branch_merge_permission,
)
from backend.api.deps import get_session, parse_actor, verify_project_capability
from backend.api.managed_pipelines.project_branch_contracts import (
    ProjectBranchMergeCreate,
    ProjectBranchMergeRunRead,
)
from backend.api.managed_pipelines.project_branch_review import run_read
from backend.api.managed_pipelines.project_branches import _authorized_branch
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.project_branches import ProjectBranchMergeRun
from backend.modules.ontology.resolution import InvalidResolutionDecisionError
from backend.modules.ontology.resolution.branch_resolution_rebase import (
    create_queued_branch_rebase_run,
)
from backend.modules.project_branches.branch_runs import UncommittedChanges
from backend.modules.project_branches.branches import enqueue_branch_run
from backend.modules.project_branches.review_access import ChangeAccess
from backend.workers.entity_resolution import enqueue_entity_resolution_run
from backend.workers.project_branches import run_project_branch_actor

router = APIRouter()


@router.post(
    "/branches/{branch_id}/merge",
    response_model=ProjectBranchMergeRunRead,
    status_code=status.HTTP_202_ACCEPTED,
)
def merge_project_branch(
    branch_id: uuid.UUID,
    body: ProjectBranchMergeCreate,
    response: Response,
    user: AuthUser = Depends(get_current_user),
) -> ProjectBranchMergeRunRead:
    """Start (or rejoin) the branch's Check & merge run.

    An API key needs ``merge:branches``, which is off by default; without it
    the answer is 403 and an operator runs Check & merge in Lodge. The run
    checks readiness first and fails, merging nothing, on a conflict or a
    failed check. 202 with a queued or running run; poll
    ``GET /branch-runs/{run_id}``. A retry while that run is active returns the
    same run, and a retry after it succeeded returns the finished run with 200,
    so a caller that lost the response never starts a second merge. 409 when no
    merge was started: no commit, another branch job running, or a latest
    commit other than ``expected_commit_id``.
    """

    require_branch_merge_permission(user)
    with selected_branch_scope(None), get_session() as session:
        branch = _authorized_branch(session, branch_id, user, allow_merged=True)
        if branch.status == "merged":
            finished = _succeeded_merge(session, branch.id)
            _require_expected_commit(session, finished, body.expected_commit_id)
            response.status_code = status.HTTP_200_OK
            return run_read(finished, ChangeAccess(session, branch))
        try:
            run = enqueue_branch_run(
                session,
                branch=branch,
                action="merge",
                actor_id=parse_actor(user),
                requested_via=merge_requested_via(user),
                leave_uncommitted=body.leave_uncommitted,
                acknowledge_type_dependents=body.acknowledge_dependents,
                acknowledge_overlaps=body.acknowledge_overlaps,
            )
        except UncommittedChanges as exc:
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "uncommitted_changes",
                    "message": str(exc),
                    "uncommitted": exc.count,
                },
            ) from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        # Checked under the branch lock ``enqueue_branch_run`` holds, so no commit
        # can land between this comparison and the run being queued.
        _require_expected_commit(session, run, body.expected_commit_id)
        session.commit()
        session.refresh(run)
        run_id = str(run.id)
        result = run_read(run, ChangeAccess(session, branch))
    if run.status == "queued":
        run_project_branch_actor.send(run_id)
    return result


class BranchResolutionRebaseRunRead(BaseModel):
    run_id: uuid.UUID
    status: str


@router.post(
    "/branches/{branch_id}/resolution-rebase",
    response_model=BranchResolutionRebaseRunRead,
    status_code=status.HTTP_202_ACCEPTED,
)
def rebase_project_branch_resolution(
    branch_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> BranchResolutionRebaseRunRead:
    """Rebase the branch's identity resolution onto Main's current revision.

    Check & merge fails ``identity_resolution`` when the branch's resolution no
    longer builds on Main's: Main resolved again after the branch did, or a
    repair on the branch rebuilt its graph. The rebase starts a new branch
    revision from Main's active revision and replays the merges only the
    branch holds, honoring cannot-links, so Main keeps every merge it has and
    the branch keeps its own; the branch then merges as a fast-forward. 202
    with a queued resolution run; poll
    ``GET /api/admin/entity-resolution-runs/{run_id}``. A retry while it is
    active returns the same run. 409 when the branch has not resolved, Main
    has no resolution, or the branch already builds on Main's.
    """

    with selected_branch_scope(None), get_session() as session:
        branch = _authorized_branch(session, branch_id, user)
        verify_project_capability(session, branch.project_id, user, "ontology.data.merge")
    with selected_branch_scope(branch.id), get_session() as session:
        try:
            run = create_queued_branch_rebase_run(
                session, branch=branch, actor_id=parse_actor(user)
            )
        except InvalidResolutionDecisionError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        session.commit()
        session.refresh(run)
        result = BranchResolutionRebaseRunRead(run_id=run.id, status=run.status)
    if result.status == "queued":
        enqueue_entity_resolution_run(run_id=result.run_id, project_branch_id=branch.id)
    return result


@router.post(
    "/branches/{branch_id}/recover-leftovers",
    response_model=ProjectBranchMergeRunRead,
    status_code=status.HTTP_202_ACCEPTED,
)
def recover_project_branch_leftovers(
    branch_id: uuid.UUID,
    response: Response,
    user: AuthUser = Depends(get_current_user),
) -> ProjectBranchMergeRunRead:
    """Reopen the uncommitted changes a merge left out of Main as an active branch.

    The changes keep their ids, ledger and history; the new branch is reviewed,
    committed and merged like any other. A change whose rows no longer exist is
    set aside and counted, not reopened. 202 with the background
    ``recover_leftovers`` run; poll ``GET /branch-runs/{run_id}``, whose report
    names the recovered branch. A retry while the run is active returns it, and
    a retry after it succeeded returns the finished run with 200. 409 when the
    branch never merged, its merge left nothing uncommitted, or another branch
    job is running.
    """

    with selected_branch_scope(None), get_session() as session:
        branch = _authorized_branch(session, branch_id, user, allow_merged=True)
        try:
            run = enqueue_branch_run(
                session,
                branch=branch,
                action="recover_leftovers",
                actor_id=parse_actor(user),
                requested_via=api_key_requested_via(user),
            )
        except ValueError as exc:
            session.rollback()
            finished = _latest_succeeded(session, branch.id, "recover_leftovers")
            if finished is None:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
            response.status_code = status.HTTP_200_OK
            return run_read(finished, ChangeAccess(session, branch))
        session.commit()
        session.refresh(run)
        run_id = str(run.id)
        result = run_read(run, ChangeAccess(session, branch))
    if run.status == "queued":
        run_project_branch_actor.send(run_id)
    return result


def _latest_succeeded(session, branch_id: uuid.UUID, action: str) -> ProjectBranchMergeRun | None:
    return session.exec(
        select(ProjectBranchMergeRun)
        .where(
            ProjectBranchMergeRun.branch_id == branch_id,
            ProjectBranchMergeRun.action == action,
            ProjectBranchMergeRun.status == "succeeded",
        )
        .order_by(col(ProjectBranchMergeRun.created_at).desc())
        .limit(1)
    ).first()


def _succeeded_merge(session, branch_id: uuid.UUID) -> ProjectBranchMergeRun:
    run = _latest_succeeded(session, branch_id, "merge")
    if run is None:
        raise HTTPException(status_code=409, detail="the branch is merged but has no merge run")
    return run


def _require_expected_commit(
    session, run: ProjectBranchMergeRun, expected_commit_id: uuid.UUID | None
) -> None:
    """Refuse when the run merges a different commit than the caller reviewed.

    Rolls back first, so a refused request queues nothing.
    """

    merging = (run.report or {}).get("commit_id")
    if expected_commit_id is not None and merging != str(expected_commit_id):
        session.rollback()
        raise HTTPException(
            status_code=409,
            detail=(
                f"the branch's latest commit is {merging}, not {expected_commit_id}; "
                "review the latest commit before merging it"
            ),
        )


@router.delete(
    "/branches/{branch_id}",
    response_model=ProjectBranchMergeRunRead,
    status_code=status.HTTP_202_ACCEPTED,
)
def delete_project_branch(
    branch_id: uuid.UUID,
    confirm_committed: bool = Query(default=False),
    user: AuthUser = Depends(get_current_user),
) -> ProjectBranchMergeRunRead:
    """Queue a recoverable branch deletion; poll the returned branch run."""
    with selected_branch_scope(None), get_session() as session:
        branch = _authorized_branch(session, branch_id, user, allow_merged=True)
        try:
            run = enqueue_branch_run(
                session,
                branch=branch,
                action="delete",
                actor_id=parse_actor(user),
                confirm_committed=confirm_committed,
                requested_via=api_key_requested_via(user),
            )
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        session.commit()
        session.refresh(run)
        run_id = str(run.id)
        result = run_read(run, ChangeAccess(session, branch))
    if run.status == "queued":
        run_project_branch_actor.send(run_id)
    return result


__all__ = ["router"]
