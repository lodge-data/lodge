"""The people operation runs name, read inside the runs' own tenant and projects."""

from __future__ import annotations

import uuid
from collections.abc import Iterable

from sqlalchemy import or_
from sqlmodel import Session, col, select

from backend.models.access.users import User
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project
from backend.modules.permissions.tenant_clause import tenant_clause


def users_in_scope(
    session: Session, runs: Iterable[OntologyOperationRun], user_ids: set[uuid.UUID]
) -> dict[uuid.UUID, User]:
    """The named users, in one query, limited to people the runs' tenant knows:
    its own users, platform accounts that belong to no tenant (system
    administrators), and the owners and members of the runs' projects. An id
    on a run is not a licence to read an account's name from another tenant."""
    if not user_ids:
        return {}
    runs = list(runs)
    tenant_ids = {run.tenant_id for run in runs}
    project_ids = {run.project_id for run in runs}
    members = select(ProjectMember.user_id).where(col(ProjectMember.project_id).in_(project_ids))
    owners = select(Project.owner_id).where(col(Project.id).in_(project_ids))
    in_scope = or_(
        col(User.id).in_(members),
        col(User.id).in_(owners),
        col(User.tenant_id).is_(None),
        *(tenant_clause(User.tenant_id, tenant_id) for tenant_id in tenant_ids),
    )
    rows = session.exec(select(User).where(col(User.id).in_(user_ids), in_scope)).all()
    return {row.id: row for row in rows}


def run_people(runs: Iterable[OntologyOperationRun]) -> set[uuid.UUID]:
    """Every person the runs name: proposer, approver, executor, output reviewer."""
    return {
        user_id
        for run in runs
        for user_id in (run.proposed_by, run.approved_by, run.executed_by, run.output_reviewed_by)
        if user_id is not None
    }


def user_label(
    users_by_id: dict[uuid.UUID, User], user_id: uuid.UUID | None, *, with_email: bool
) -> str | None:
    """How to name a person: their display name, trimmed. A person with no name
    is named by their email only when ``with_email`` (a caller allowed to
    review runs), otherwise None. None for nobody, or a person not in scope."""
    user = users_by_id.get(user_id) if user_id is not None else None
    if user is None:
        return None
    name = (user.display_name or "").strip()
    return name or (user.email if with_email else None) or None


def display_name(users_by_id: dict[uuid.UUID, User], user_id: uuid.UUID | None) -> str | None:
    """A person's display name, never their email: what an effect writes."""
    return user_label(users_by_id, user_id, with_email=False)


__all__ = ["display_name", "run_people", "user_label", "users_in_scope"]
