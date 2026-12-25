"""Project-branch context supplied to the Lodge agent prompt."""

from __future__ import annotations

import uuid
from collections.abc import Callable

from sqlmodel import Session

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.models.project_branches import ProjectBranch


def load_project_branch_context(
    *,
    project_id: uuid.UUID,
    session_factory: Callable[[], Session],
) -> dict[str, str] | None:
    project_branch_id = current_project_branch_id()
    if project_branch_id is None:
        return None
    with session_factory() as session:
        branch = session.get(ProjectBranch, project_branch_id)
        if (
            branch is None
            or branch.project_id != project_id
            or branch.archived_at is not None
        ):
            return None
        return {
            "id": str(branch.id),
            "name": branch.name,
            "status": branch.status,
        }


__all__ = ["load_project_branch_context"]
