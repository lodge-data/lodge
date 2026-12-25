"""Creation and authorization helpers for project branches."""

from __future__ import annotations

import uuid

from sqlmodel import Session

from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project


def create_project_branch(
    session: Session,
    *,
    project: Project,
    name: str,
    actor_id: uuid.UUID | None,
    description: str | None = None,
) -> ProjectBranch:
    """Create one isolated project working tree from Main."""

    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=name.strip(),
        description=description,
        created_by=actor_id,
    )
    session.add(branch)
    session.flush()
    return branch


def active_branch(
    session: Session,
    *,
    project: Project,
    branch_id: uuid.UUID,
) -> ProjectBranch | None:
    branch = session.get(ProjectBranch, branch_id)
    if (
        branch is None
        or branch.project_id != project.id
        or branch.tenant_id != project.tenant_id
        or branch.archived_at is not None
        or branch.status != "active"
    ):
        return None
    return branch


__all__ = [
    "active_branch",
    "create_project_branch",
]
