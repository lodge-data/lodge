"""Joining Main by membership: the member row and the residual branch of a merge.

A merge records the branch in ``project_main_members``; ``branch_visibility``
then counts its rows in every layered table as Main, without rewriting them.
What the merge does not accept moves to a hidden residual branch before the
flip (docs/architecture/project-branch-layered-main.md).
"""

from __future__ import annotations

import uuid

from sqlmodel import Session

from backend.models.base import utcnow
from backend.models.project_branches import (
    ProjectBranch,
    ProjectBranchCommit,
    ProjectBranchMergeRun,
)
from backend.models.project_main_members import ProjectMainMember, ProjectMainMemberLayer

#: The purpose of a hidden branch that keeps rows a merge did not promote.
RESIDUAL_PURPOSE = "merge_residual"


def create_residual_branch(
    session: Session,
    *,
    branch: ProjectBranch,
    name: str,
    description: str,
    created_by: uuid.UUID | None,
) -> ProjectBranch:
    """A hidden, archived branch of ``branch``'s project that keeps rows out of Main."""

    residual = ProjectBranch(
        tenant_id=branch.tenant_id,
        project_id=branch.project_id,
        name=name[:256],
        description=description,
        status="archived",
        purpose=RESIDUAL_PURPOSE,
        created_by=created_by,
        archived_at=utcnow(),
    )
    session.add(residual)
    session.flush()
    return residual


def join_main(
    session: Session,
    *,
    branch: ProjectBranch,
    run: ProjectBranchMergeRun,
    commit: ProjectBranchCommit,
    residual: ProjectBranch,
) -> None:
    """Make ``branch``'s rows Main's by membership.

    The layer row is still written with the member: the adoption triggers
    installed by migration 0602 read ``project_main_member_layers`` to decide
    which members are Main outside the merge-in-place tables.
    """

    session.add(
        ProjectMainMember(
            tenant_id=branch.tenant_id,
            project_id=branch.project_id,
            branch_id=branch.id,
            merge_run_id=run.id,
            commit_id=commit.id,
            residual_branch_id=residual.id,
            joined_at=utcnow(),
        )
    )
    session.flush()
    session.add(ProjectMainMemberLayer(tenant_id=branch.tenant_id, branch_id=branch.id))
    session.flush()


__all__ = ["RESIDUAL_PURPOSE", "create_residual_branch", "join_main"]
