"""Recoverable project-branch retirement and restoration."""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import (
    main_branch_scope_for_promotion,
    selected_branch_scope,
)
from backend.models.base import utcnow
from backend.models.project_branches import ProjectBranch
from backend.modules.events import emit_domain_event
from backend.modules.project_branches.purge import (
    Checkpoint,
    ProgressCallback,
    detach_conversation_plane,
)


def archive_project_branch(
    session: Session,
    *,
    branch: ProjectBranch,
    actor_id: uuid.UUID | None,
    publish_progress: ProgressCallback = None,
    checkpoint: Checkpoint = None,
) -> dict[str, Any]:
    """Hide a branch without destroying its worktree, history, or blobs."""

    if checkpoint is not None:
        checkpoint()
    detached = detach_conversation_plane(session, branch.id, checkpoint=checkpoint)
    branch.status = "deleted"
    branch.archived_at = utcnow()
    session.add(branch)
    if publish_progress is not None:
        publish_progress("archiving", 1, 1, sum(detached.values()))
    with main_branch_scope_for_promotion(session):
        emit_domain_event(
            session,
            "project.branch.deleted",
            actor_id=actor_id,
            project_id=branch.project_id,
            tenant_id=branch.tenant_id,
            payload={"branch_id": str(branch.id), "branch_name": branch.name},
        )
    return {
        "action": "delete",
        "recoverable": True,
        "detached_conversation_rows": detached,
        "restore_with": {
            "tool": "control_project_branch",
            "input": {"action": "restore", "branch_id": str(branch.id)},
        },
    }


def branch_name_taken(session: Session, branch: ProjectBranch, name: str) -> bool:
    """Whether another live branch of ``branch``'s project already uses ``name``."""

    return (
        session.exec(
            select(ProjectBranch.id)
            .where(ProjectBranch.project_id == branch.project_id)
            .where(ProjectBranch.tenant_id == branch.tenant_id)
            .where(ProjectBranch.name == name)
            .where(ProjectBranch.id != branch.id)
            .where(col(ProjectBranch.archived_at).is_(None))
            .limit(1)
        ).first()
        is not None
    )


def restore_project_branch(
    session: Session,
    *,
    branch: ProjectBranch,
    actor_id: uuid.UUID | None,
) -> ProjectBranch:
    """Restore one recoverably deleted branch after validating its name."""

    if branch.status != "deleted" or branch.archived_at is None:
        raise ValueError("only a deleted project branch can be restored")
    if branch_name_taken(session, branch, branch.name):
        raise ValueError(
            f"an active project branch named {branch.name!r} already exists; "
            "rename it before restoring this branch"
        )

    # Restore is a control-plane write, even when the caller currently has a
    # different branch checked out. Keep the exact-ID authorization at the API
    # or tool boundary, then narrowly return to Main for this one lifecycle row
    # and its audit event.
    with selected_branch_scope(None):
        branch.status = "merged" if branch.merged_at is not None else "active"
        branch.archived_at = None
        session.add(branch)
        session.flush()
        emit_domain_event(
            session,
            "project.branch.restored",
            actor_id=actor_id,
            project_id=branch.project_id,
            tenant_id=branch.tenant_id,
            payload={"branch_id": str(branch.id), "branch_name": branch.name},
        )
    return branch


__all__ = ["archive_project_branch", "branch_name_taken", "restore_project_branch"]
