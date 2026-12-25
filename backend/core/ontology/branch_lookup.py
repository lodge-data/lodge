"""The one read of which project a branch belongs to, and its status."""

from __future__ import annotations

import uuid

from sqlmodel import Session, col, select

from backend.models.project_branches import ProjectBranch


def branch_project_and_status(
    branch_id: uuid.UUID, session: Session | None = None
) -> tuple[uuid.UUID, str] | None:
    """``(project id, status)`` of a branch, or ``None`` when no such branch exists.

    Without ``session`` the read runs on the control pool, as the branch
    middleware does for every branch request. With one, it runs there and sees
    every branch whatever the selected scope, for callers that already hold a
    session and must not open a second connection.
    """

    if session is not None:
        row = session.exec(
            select(ProjectBranch.project_id, ProjectBranch.status)
            .where(col(ProjectBranch.id) == branch_id)
            .execution_options(include_all_project_branches=True)
        ).first()
        return None if row is None else (row[0], row[1])
    from backend.core.db.session import get_control_session

    with get_control_session() as control:
        branch = control.get(ProjectBranch, branch_id)
        return None if branch is None else (branch.project_id, branch.status)


__all__ = ["branch_project_and_status"]
