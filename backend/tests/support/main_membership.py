"""Shared setup for tests of layered Main membership (docs/architecture/project-branch-layered-main.md)."""

from __future__ import annotations

from datetime import datetime, timezone

from sqlmodel import Session

from backend.models.project_branches import (
    ProjectBranch,
    ProjectBranchCommit,
    ProjectBranchMergeRun,
)
from backend.models.project_main_members import ProjectMainMember, ProjectMainMemberLayer
from backend.models.projects.projects import Project


def create_branch(session: Session, project: Project, name: str) -> ProjectBranch:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=name,
        clock_at=datetime.now(timezone.utc),
        status="active",
    )
    session.add(branch)
    session.flush()
    return branch


def join_main(session: Session, project: Project, branch: ProjectBranch) -> None:
    branch.status = "merged"
    commit = ProjectBranchCommit(
        tenant_id=project.tenant_id,
        project_id=project.id,
        branch_id=branch.id,
        message="merge",
        tree_fingerprint="f",
        seq=1,
    )
    run = ProjectBranchMergeRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        branch_id=branch.id,
        action="merge",
    )
    session.add_all([branch, commit, run])
    session.flush()
    session.add(
        ProjectMainMember(
            tenant_id=project.tenant_id,
            project_id=project.id,
            branch_id=branch.id,
            merge_run_id=run.id,
            commit_id=commit.id,
            joined_at=datetime.now(timezone.utc),
        )
    )
    session.flush()
    session.add(ProjectMainMemberLayer(tenant_id=project.tenant_id, branch_id=branch.id))
    session.flush()
