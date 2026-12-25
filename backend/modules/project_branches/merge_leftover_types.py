"""The bounded residual-branch lookup and results for merge recovery."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlmodel import Session, select

from backend.models.project_branches import ProjectBranch
from backend.models.project_main_members import ProjectMainMember
from backend.modules.project_branches.lifecycle import branch_name_taken


@dataclass(frozen=True)
class MergeLeftovers:
    """The uncommitted changes a merge left out of Main, and where they are kept."""

    residual_branch_id: uuid.UUID
    changes: int
    examples: list[str]
    recovered_branch_id: uuid.UUID | None


@dataclass(frozen=True)
class LeftoverRecovery:
    """What a recovery brought back, and what it could not."""

    branch: ProjectBranch | None
    recovered: int
    unrecoverable: int
    unrecoverable_examples: list[str]

    def report(self) -> dict[str, Any]:
        return {
            "action": "recover_leftovers",
            "recovered_branch_id": str(self.branch.id) if self.branch else None,
            "recovered_branch_name": self.branch.name if self.branch else None,
            "recovered_changes": self.recovered,
            "unrecoverable_changes": self.unrecoverable,
            "unrecoverable_examples": self.unrecoverable_examples,
        }


def residual_for_member(
    session: Session, member: ProjectMainMember | None, *, lock: bool = False
) -> ProjectBranch | None:
    """Resolve only the admitted membership's residual in the same project."""
    if member is None or member.residual_branch_id is None:
        return None
    query = select(ProjectBranch).where(
        ProjectBranch.id == member.residual_branch_id,
        ProjectBranch.project_id == member.project_id,
    )
    if lock:
        query = query.with_for_update()
    return session.exec(query.execution_options(include_all_project_branches=True)).first()


def available_recovery_name(session: Session, branch: ProjectBranch, base: str) -> str:
    name, suffix = base[:240], 2
    while branch_name_taken(session, branch, name):
        name, suffix = f"{base[:240]} {suffix}", suffix + 1
    return name
