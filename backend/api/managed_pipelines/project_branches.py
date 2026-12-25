"""Stage, commit, merge, delete, and cancel APIs for project branches."""

from __future__ import annotations

import asyncio
import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.exc import OperationalError
from sqlmodel import col, select

from backend.api.auth import get_current_user
from backend.api.auth.api_key_access import (
    api_key_requested_via,
    merge_requested_via,
    require_branch_merge_permission,
)
from backend.api.deps import (
    get_session,
    parse_actor,
    verify_project_access,
    verify_project_capability,
)
from backend.api.managed_pipelines.project_branch_contracts import (
    ProjectBranchChangeRead,
    ProjectBranchChangeUpdate,
    ProjectBranchCommitRead,
    ProjectBranchMergeRunRead,
    ProjectBranchReviewRead,
    ProjectBranchRunCreate,
    ProjectBranchSwitchLockRead,
    change_read,
)
from backend.api.managed_pipelines.project_branch_review import (
    leftovers_read,
    require_visible_change,
    review_availability,
    review_changes,
    run_access,
    run_read,
)
from backend.api.managed_pipelines.project_branch_switch_lock import (
    owned_branch_conversation_ids,
    switch_lock_state,
)
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.project_branches import (
    ProjectBranch,
    ProjectBranchCommit,
    ProjectBranchMergeRun,
)
from backend.modules.project_branches.branch_overlap_checks import branch_overlap_checks
from backend.modules.project_branches.branch_runs import UncommittedChanges
from backend.modules.project_branches.branches import (
    enqueue_branch_run,
    latest_branch_commit,
    request_branch_run_cancel,
    set_change_staged,
)
from backend.modules.project_branches.foreign_link_checks import (
    deleted_entity_ids,
    foreign_link_targets_check,
    inbound_link_check,
)
from backend.modules.project_branches.merge_layered_foreign_report import foreign_facts_review
from backend.modules.project_branches.merge_leftovers import merge_leftovers
from backend.modules.project_branches.review_access import ChangeAccess
from backend.modules.project_branches.stage_state import load_stage_state
from backend.workers.project_branches import run_project_branch_actor

router = APIRouter()

_AGENT_STOP_TIMEOUT_SECONDS = 15.0
_AGENT_STOP_POLL_SECONDS = 0.1


@router.get(
    "/branches/switch-lock",
    response_model=ProjectBranchSwitchLockRead,
)
async def branch_switch_lock(
    project_id: uuid.UUID = Query(),
    branch_id: uuid.UUID | None = Query(default=None),
    user: AuthUser = Depends(get_current_user),
) -> ProjectBranchSwitchLockRead:
    """Block a UI scope change while an agent still owns the selected branch."""
    actor_id = parse_actor(user)
    with get_session() as session:
        project = verify_project_access(session, project_id, user)
        verify_project_capability(session, project.id, user, "branch.read")
        if branch_id is not None:
            branch = session.get(ProjectBranch, branch_id)
            if (
                branch is None
                or branch.project_id != project.id
                or branch.tenant_id != project.tenant_id
                or branch.archived_at is not None
            ):
                raise HTTPException(status_code=404, detail="Project branch not found")
    return await switch_lock_state(
        project_id=project.id,
        branch_id=branch_id,
        actor_id=actor_id,
    )


@router.post(
    "/branches/stop-agents",
    response_model=ProjectBranchSwitchLockRead,
)
async def stop_branch_agents_before_switch(
    project_id: uuid.UUID = Query(),
    branch_id: uuid.UUID | None = Query(default=None),
    user: AuthUser = Depends(get_current_user),
) -> ProjectBranchSwitchLockRead:
    """Stop this operator's hidden or visible agent runs before checkout."""

    from backend.api.research.stream import run_manager
    from backend.core.agent.goal_state import stop_active_goal
    from backend.core.ontology.branch_scope import selected_branch_scope

    actor_id = parse_actor(user)
    with get_session() as session:
        project = verify_project_access(session, project_id, user)
        verify_project_capability(session, project.id, user, "branch.write")
        if branch_id is not None:
            branch = session.get(ProjectBranch, branch_id)
            if (
                branch is None
                or branch.project_id != project.id
                or branch.tenant_id != project.tenant_id
                or branch.archived_at is not None
            ):
                raise HTTPException(status_code=404, detail="Project branch not found")
        conversation_ids = owned_branch_conversation_ids(
            session,
            project_id=project.id,
            branch_id=branch_id,
            actor_id=actor_id,
        )

    if conversation_ids:
        await asyncio.gather(*(run_manager.cancel(value) for value in conversation_ids))
        with selected_branch_scope(branch_id):
            with get_session() as session:
                for conversation_id in conversation_ids:
                    stop_active_goal(
                        session,
                        conversation_id=conversation_id,
                        reason="operator switched project branches",
                    )

    deadline = asyncio.get_running_loop().time() + _AGENT_STOP_TIMEOUT_SECONDS
    while True:
        state = await switch_lock_state(
            project_id=project.id,
            branch_id=branch_id,
            actor_id=actor_id,
        )
        if not state.blocked or asyncio.get_running_loop().time() >= deadline:
            return state
        await asyncio.sleep(_AGENT_STOP_POLL_SECONDS)


@router.get(
    "/branches/{branch_id}/changes",
    response_model=ProjectBranchReviewRead,
)
def review_branch(
    branch_id: uuid.UUID,
    limit: int = Query(default=100, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    search: str | None = Query(default=None, max_length=256),
    state: Literal["untracked", "modified", "deleted", "staged", "committed"] | None = Query(
        default=None
    ),
    kind: str | None = Query(default=None, max_length=64),
    commit_id: uuid.UUID | None = Query(default=None),
    merged: bool = Query(default=False),
    user: AuthUser = Depends(get_current_user),
) -> ProjectBranchReviewRead:
    with get_session() as session:
        branch = _authorized_branch(session, branch_id, user, capability="branch.read")
        access = ChangeAccess(session, branch)
        try:
            page = review_changes(
                session,
                branch,
                access,
                limit=limit,
                offset=offset,
                search=search,
                state=state,
                kind=kind,
                commit_id=commit_id,
                merged=merged,
            )
            has_staged, has_uncommitted = review_availability(session, branch)
            latest_run = session.exec(
                select(ProjectBranchMergeRun)
                .where(ProjectBranchMergeRun.branch_id == branch.id)
                .order_by(col(ProjectBranchMergeRun.created_at).desc())
                .limit(1)
            ).first()
            commit = latest_branch_commit(session, branch)
            foreign_facts = foreign_facts_review(session, branch.id)
            foreign_links = foreign_link_targets_check(session, branch)
            inbound = inbound_link_check(
                session, branch, deleted_entity_ids(session, branch.id), include_details=True
            )
            overlaps = branch_overlap_checks(session, branch, include_details=True)
            leftovers = leftovers_read(
                merge_leftovers(session, branch) if branch.merged_at else None, session, access
            )
            run = None if latest_run is None else run_read(latest_run, access)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except OperationalError as exc:
            raise HTTPException(
                status_code=503, detail="Branch inspection timed out. Narrow the filter or retry."
            ) from exc
        return ProjectBranchReviewRead(
            ready=False,
            commit_id=commit.id if commit else None,
            committed_count=None,
            staged_count=None,
            untracked_count=None,
            modified_count=None,
            # Informational and structural overlap checks surfaced before merge.
            checks=[*([foreign_facts] if foreign_facts else []), foreign_links, inbound, *overlaps],
            foreign_facts=foreign_facts["tables"] if foreign_facts else [],
            checks_deferred=True,
            has_staged=has_staged,
            has_uncommitted=has_uncommitted,
            changes=page.changes,
            total_changes=None,
            changes_truncated=page.has_more,
            hidden_changes=page.hidden,
            merged_changes=page.merged,
            offset=offset,
            has_more=page.has_more,
            latest_commit=(
                ProjectBranchCommitRead.model_validate(commit) if commit is not None else None
            ),
            latest_run=run,
            merge_leftovers=leftovers,
        )


@router.get("/branches/{branch_id}/commits", response_model=list[ProjectBranchCommitRead])
def branch_commit_history(
    branch_id: uuid.UUID,
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    user: AuthUser = Depends(get_current_user),
) -> list[ProjectBranchCommitRead]:
    with get_session() as session:
        branch = _authorized_branch(session, branch_id, user, capability="branch.read")
        rows = session.exec(
            select(ProjectBranchCommit)
            .where(ProjectBranchCommit.branch_id == branch.id)
            .order_by(col(ProjectBranchCommit.seq).desc())
            .offset(offset)
            .limit(limit)
        ).all()
        return [ProjectBranchCommitRead.model_validate(row) for row in rows]


@router.patch(
    "/branches/{branch_id}/changes/{change_id}",
    response_model=ProjectBranchChangeRead,
)
def update_branch_change(
    branch_id: uuid.UUID,
    change_id: uuid.UUID,
    body: ProjectBranchChangeUpdate,
    user: AuthUser = Depends(get_current_user),
) -> ProjectBranchChangeRead:
    with selected_branch_scope(None), get_session() as session:
        branch = _authorized_branch(session, branch_id, user)
        session.exec(
            select(ProjectBranch).where(ProjectBranch.id == branch.id).with_for_update()
        ).one()
        session.refresh(branch)
        require_visible_change(ChangeAccess(session, branch), change_id)
        try:
            change = set_change_staged(
                session,
                branch=branch,
                change_id=change_id,
                staged=body.staged,
                actor_id=parse_actor(user),
            )
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        session.commit()
        session.refresh(change)
        return change_read(change, load_stage_state(session, branch.id))


@router.post(
    "/branches/{branch_id}/merge-runs",
    response_model=ProjectBranchMergeRunRead,
    status_code=status.HTTP_202_ACCEPTED,
)
def start_branch_run(
    branch_id: uuid.UUID,
    body: ProjectBranchRunCreate,
    user: AuthUser = Depends(get_current_user),
) -> ProjectBranchMergeRunRead:
    if body.action == "merge":
        require_branch_merge_permission(user)
    with selected_branch_scope(None), get_session() as session:
        branch = _authorized_branch(session, branch_id, user, allow_merged=body.action == "delete")
        try:
            run = enqueue_branch_run(
                session,
                branch=branch,
                action=body.action,
                actor_id=parse_actor(user),
                confirm_committed=body.confirm_committed,
                message=body.message,
                change_ids=body.change_ids,
                expected_commit_id=body.expected_commit_id,
                resolutions=body.resolutions,
                requested_via=(
                    merge_requested_via(user)
                    if body.action == "merge"
                    else api_key_requested_via(user)
                ),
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
        session.commit()
        session.refresh(run)
        run_id = str(run.id)
        response = run_read(run, ChangeAccess(session, branch))
    if run.status == "queued":
        run_project_branch_actor.send(run_id)
    return response


@router.get(
    "/branch-runs/{run_id}",
    response_model=ProjectBranchMergeRunRead,
)
def get_branch_run(
    run_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> ProjectBranchMergeRunRead:
    with get_session() as session:
        run = session.get(ProjectBranchMergeRun, run_id)
        if run is None:
            raise HTTPException(status_code=404, detail="Branch run not found")
        verify_project_access(session, run.project_id, user)
        verify_project_capability(session, run.project_id, user, "branch.read")
        return run_read(run, run_access(session, run))


@router.post(
    "/branch-runs/{run_id}/cancel",
    response_model=ProjectBranchMergeRunRead,
)
def cancel_branch_run(
    run_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> ProjectBranchMergeRunRead:
    with selected_branch_scope(None), get_session() as session:
        run = session.get(ProjectBranchMergeRun, run_id)
        if run is None:
            raise HTTPException(status_code=404, detail="Branch run not found")
        verify_project_access(session, run.project_id, user)
        verify_project_capability(session, run.project_id, user, "branch.write")
        request_branch_run_cancel(session, run=run)
        session.commit()
        session.refresh(run)
        return run_read(run, run_access(session, run))


def _authorized_branch(
    session,
    branch_id: uuid.UUID,
    user: AuthUser,
    *,
    capability: str = "branch.write",
    allow_merged: bool = False,
) -> ProjectBranch:
    branch = session.get(ProjectBranch, branch_id)
    if (
        branch is None
        or branch.archived_at is not None
        or branch.status
        not in (
            {"active", "merging", "deleting", "merged"}
            if capability == "branch.read" or allow_merged
            else {"active", "merging", "deleting"}
        )
    ):
        raise HTTPException(status_code=404, detail="Project branch not found")
    project = verify_project_access(session, branch.project_id, user)
    verify_project_capability(session, project.id, user, capability)
    if branch.tenant_id != project.tenant_id:
        raise HTTPException(status_code=404, detail="Project branch not found")
    return branch


__all__ = ["router"]
