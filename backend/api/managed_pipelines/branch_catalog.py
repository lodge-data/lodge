"""Create and list project branches."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, or_, select

from backend.api.auth import get_current_user
from backend.api.deps import (
    get_session,
    parse_actor,
    verify_project_access,
    verify_project_capability,
)
from backend.api.managed_pipelines.project_branch_contracts import (
    ProjectBranchCreate,
    ProjectBranchRead,
    ProjectBranchTouchedResourceRead,
)
from backend.core.auth.base import AuthUser
from backend.models.project_branches import ProjectBranch
from backend.modules.project_branches.branch_catalog_summary import summarize_project_branches
from backend.modules.project_branches.lifecycle import restore_project_branch
from backend.modules.project_branches.service import create_project_branch

router = APIRouter()


def _serialize_branches(
    session: Session,
    *,
    project_id: uuid.UUID,
    branches: list[ProjectBranch],
) -> list[ProjectBranchRead]:
    summaries = summarize_project_branches(session, project_id=project_id, branches=branches)
    results: list[ProjectBranchRead] = []
    for branch in branches:
        base = ProjectBranchRead.model_validate(branch)
        extra = summaries.get(branch.id)
        if extra:
            touched = [
                ProjectBranchTouchedResourceRead.model_validate(item)
                for item in extra["touched_resources"]
            ]
            base = base.model_copy(update={**extra, "touched_resources": touched})
        results.append(base)
    return results


@router.post(
    "/branches",
    response_model=ProjectBranchRead,
    status_code=status.HTTP_201_CREATED,
)
def create_branch(
    body: ProjectBranchCreate,
    user: AuthUser = Depends(get_current_user),
) -> ProjectBranchRead:
    with get_session() as session:
        project = verify_project_access(session, body.project_id, user)
        verify_project_capability(session, project.id, user, "branch.write")
        branch = create_project_branch(
            session,
            project=project,
            name=body.name.strip(),
            description=body.description,
            actor_id=parse_actor(user),
        )
        session.commit()
        session.refresh(branch)
        return _serialize_branches(session, project_id=project.id, branches=[branch])[0]


@router.get("/branches", response_model=list[ProjectBranchRead])
def list_branches(
    project_id: uuid.UUID = Query(),
    include_deleted: bool = Query(default=False),
    user: AuthUser = Depends(get_current_user),
) -> list[ProjectBranchRead]:
    with get_session() as session:
        project = verify_project_access(session, project_id, user)
        verify_project_capability(session, project.id, user, "branch.read")
        query = (
            select(ProjectBranch)
            .where(ProjectBranch.project_id == project.id)
            .where(ProjectBranch.tenant_id == project.tenant_id)
            .order_by(col(ProjectBranch.updated_at).desc())
        )
        if include_deleted:
            query = query.where(
                or_(
                    col(ProjectBranch.archived_at).is_(None),
                    ProjectBranch.status == "deleted",
                )
            )
        else:
            query = query.where(col(ProjectBranch.archived_at).is_(None))
        rows = list(session.exec(query).all())
        return _serialize_branches(session, project_id=project.id, branches=rows)


@router.post("/branches/{branch_id}/restore", response_model=ProjectBranchRead)
def restore_branch(
    branch_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> ProjectBranchRead:
    with get_session() as session:
        branch = session.get(ProjectBranch, branch_id)
        if branch is None or branch.archived_at is None or branch.status != "deleted":
            raise HTTPException(status_code=404, detail="Deleted branch not found")
        project = verify_project_access(session, branch.project_id, user)
        verify_project_capability(session, project.id, user, "branch.write")
        if branch.tenant_id != project.tenant_id:
            raise HTTPException(status_code=404, detail="Deleted branch not found")
        try:
            restore_project_branch(session, branch=branch, actor_id=parse_actor(user))
            session.commit()
        except ValueError as exc:
            session.rollback()
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except IntegrityError as exc:
            session.rollback()
            raise HTTPException(
                status_code=409,
                detail="An active branch with this name already exists",
            ) from exc
        session.refresh(branch)
        return _serialize_branches(session, project_id=project.id, branches=[branch])[0]
