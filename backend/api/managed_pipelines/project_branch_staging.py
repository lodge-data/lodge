"""Stage or unstage many branch changes in one request.

The bulk spelling of ``PATCH /branches/{branch_id}/changes/{change_id}``: the
same branch authorization, branch lock and staging semantics, written as one
statement (``stage_state.set_staged_where``) instead of one request per change.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException
from sqlmodel import col, select

from backend.api.auth import get_current_user
from backend.api.deps import get_session, parse_actor
from backend.api.managed_pipelines.project_branch_contracts import (
    ProjectBranchChangeStage,
    ProjectBranchStageRead,
    ProjectBranchStageSkip,
)
from backend.api.managed_pipelines.project_branches import _authorized_branch
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.project_branches import ProjectBranch, ProjectBranchChange
from backend.modules.project_branches.branch_change_queries import (
    branch_changes_query,
    stage_selection,
)
from backend.modules.project_branches.review_access import ChangeAccess

router = APIRouter()


@router.post("/branches/{branch_id}/changes/stage", response_model=ProjectBranchStageRead)
def stage_branch_changes(
    branch_id: uuid.UUID,
    body: ProjectBranchChangeStage,
    user: AuthUser = Depends(get_current_user),
) -> ProjectBranchStageRead:
    """Stage (or unstage) up to 1,000 listed changes, or every change matching filters.

    ``all_matching`` with no filter and no ``limit`` stages or unstages the
    whole branch with one branch write. ``limit`` flips at most that many
    matching changes in review order, so a large branch can be committed in
    parts. 404 when a listed change is not on this branch; 409 when the branch
    is not writable (a branch job is running).
    """

    with selected_branch_scope(None), get_session() as session:
        branch = _authorized_branch(session, branch_id, user)
        session.exec(
            select(ProjectBranch).where(ProjectBranch.id == branch.id).with_for_update()
        ).one()
        session.refresh(branch)
        access = ChangeAccess(session, branch)
        changes = None
        # A name search must not act on, or count, a change the caller cannot see.
        excluded = (
            access.hidden_in(branch_changes_query(session, branch, search=body.search))
            if body.change_ids is None and body.search
            else set()
        )
        if body.change_ids is not None:
            wanted = list(dict.fromkeys(body.change_ids))
            changes = list(
                session.exec(
                    select(ProjectBranchChange).where(
                        col(ProjectBranchChange.id).in_(wanted),
                        ProjectBranchChange.branch_id == branch.id,
                    )
                ).all()
            )
            hidden = access.hidden(changes)
            changes = [change for change in changes if change.id not in hidden]
            missing = sorted(set(wanted) - {change.id for change in changes}, key=str)
            if missing:
                raise HTTPException(
                    status_code=404,
                    detail=f"branch change(s) not found: {', '.join(map(str, missing))}",
                )
        try:
            applied, skipped = stage_selection(
                session,
                branch=branch,
                changes=changes,
                filters={
                    "kinds": [body.kind] if body.kind else None,
                    "states": [body.state] if body.state else None,
                    "search": body.search,
                },
                staged=body.staged,
                actor_id=parse_actor(user),
                limit=body.limit,
                exclude_ids=sorted(excluded),
            )
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        session.commit()
        shown, hidden_skipped = access.visible(skipped)
        return ProjectBranchStageRead(
            staged=body.staged,
            applied=applied,
            skipped=[
                ProjectBranchStageSkip(id=change.id, display_name=change.display_name)
                for change in shown
            ],
            hidden_skipped=hidden_skipped,
        )


__all__ = ["router"]
