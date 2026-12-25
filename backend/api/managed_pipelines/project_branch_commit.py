"""Commit a project branch's staged changes: the API spelling of ``git commit``."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Response, status

from backend.api.auth import get_current_user
from backend.api.auth.api_key_access import api_key_requested_via
from backend.api.deps import get_session, parse_actor
from backend.api.managed_pipelines.project_branch_contracts import (
    ProjectBranchCommitCreate,
    ProjectBranchCommitRead,
    ProjectBranchMergeRunRead,
)
from backend.api.managed_pipelines.project_branch_review import run_read
from backend.api.managed_pipelines.project_branches import _authorized_branch
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.modules.project_branches.branch_commit_bulk import (
    INLINE_COMMIT_LIMIT,
    exceeds_inline_commit,
)
from backend.modules.project_branches.branches import commit_staged_changes, enqueue_branch_run
from backend.modules.project_branches.review_access import ChangeAccess
from backend.modules.project_branches.stage_state import uncommitted_changes
from backend.workers.project_branches import run_project_branch_actor

router = APIRouter()


@router.post(
    "/branches/{branch_id}/commits",
    response_model=ProjectBranchCommitRead | ProjectBranchMergeRunRead,
    status_code=status.HTTP_201_CREATED,
)
def commit_project_branch(
    branch_id: uuid.UUID,
    body: ProjectBranchCommitCreate,
    response: Response,
    user: AuthUser = Depends(get_current_user),
) -> ProjectBranchCommitRead | ProjectBranchMergeRunRead:
    """Commit every staged change, like ``git commit``.

    201 with the commit when it fits in this request, and ``uncommitted_after``,
    the changes it did not include. A larger staging is never refused or
    split: 202 with the background ``commit`` run that takes all of it; poll
    ``GET /branch-runs/{run_id}``.
    """

    with selected_branch_scope(None), get_session() as session:
        branch = _authorized_branch(session, branch_id, user)
        # Either answer is safe unlocked: both paths lock the branch themselves.
        if exceeds_inline_commit(session, branch, INLINE_COMMIT_LIMIT):
            try:
                run = enqueue_branch_run(
                    session,
                    branch=branch,
                    action="commit",
                    actor_id=parse_actor(user),
                    message=body.message,
                    requested_via=api_key_requested_via(user),
                )
            except ValueError as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
            session.commit()
            session.refresh(run)
            if run.status == "queued":
                run_project_branch_actor.send(str(run.id))
            response.status_code = status.HTTP_202_ACCEPTED
            return run_read(run, ChangeAccess(session, branch))
        try:
            commit = commit_staged_changes(
                session, branch=branch, actor_id=parse_actor(user), message=body.message
            )
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        uncommitted, _ = uncommitted_changes(session, branch.id, example_limit=0)
        session.commit()
        session.refresh(commit)
        return ProjectBranchCommitRead.model_validate(commit).model_copy(
            update={"uncommitted_after": uncommitted}
        )
