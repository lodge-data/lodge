"""Current-user project routes."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends

from backend.api.auth.dependencies import get_current_user
from backend.api.response_docs import OpenResponse
from backend.core.auth.base import AuthUser

router = APIRouter()


class MyProject(OpenResponse):
    id: uuid.UUID
    name: str


@router.get("/me/projects", response_model=list[MyProject])
def my_projects(user: AuthUser = Depends(get_current_user)) -> list[dict]:
    """Return the current user's projects."""
    from sqlmodel import col, select

    from backend.api.deps import get_session, visible_project_ids
    from backend.models.projects.projects import Project

    with get_session() as session:
        project_ids = visible_project_ids(session, user)
        if not project_ids:
            return []
        projects = session.exec(
            select(Project)
            .where(col(Project.id).in_(list(project_ids)))
            .order_by(col(Project.name))
        ).all()
        return [{"id": str(p.id), "name": p.name} for p in projects]


__all__ = ["MyProject", "my_projects", "router"]
