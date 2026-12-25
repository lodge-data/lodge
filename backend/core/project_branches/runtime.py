"""Branch routing primitives for durable background work.

Queue messages do not inherit request context. Every branch-owned job must
therefore carry its project-branch id into the worker, while recovery sweeps
must deliberately visit Main and each active branch. Keeping both operations
here makes branch liveness as explicit as branch read/write isolation.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator

from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.models.project_branches import ProjectBranch


def current_project_branch_argument() -> str | None:
    """Serialize the selected branch for a durable queue message."""

    project_branch_id = current_project_branch_id()
    return str(project_branch_id) if project_branch_id is not None else None


def parse_project_branch_argument(value: str | uuid.UUID | None) -> uuid.UUID | None:
    """Parse worker routing metadata, rejecting malformed branch ids."""

    if value is None or isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value))
    except (AttributeError, TypeError, ValueError) as exc:
        raise ValueError("invalid project branch id") from exc


def resolve_project_branch_argument(value: str | uuid.UUID | None) -> uuid.UUID | None:
    """Resolve a route only when it matches broker-restored branch scope.

    The explicit actor argument is useful audit metadata, but it is not an
    authority to switch branches. The broker-stamped context remains the
    boundary; disagreement means a buggy or forged queue message and fails
    closed.
    """

    broker_scope = current_project_branch_id()
    explicit_scope = broker_scope if value is None else parse_project_branch_argument(value)
    if explicit_scope != broker_scope:
        raise ValueError("project branch route does not match queue context")
    return broker_scope


def project_branch_is_active(
    session: Session, project_branch_id: uuid.UUID, *, lock: bool = False
) -> bool:
    """Whether a branch can still receive work: present, active, not archived.

    Durable jobs that carry a branch id must check this before running. A
    branch that was merged, discarded or archived accepts no work, so a job
    routed to it can only fail and should be dropped by its owner instead.

    ``lock`` serializes starting work with a concurrent branch closure until
    the worker transaction commits. Ordinary liveness probes need no lock.
    """
    statement = (
        select(ProjectBranch.id)
        .where(ProjectBranch.id == project_branch_id)
        .where(ProjectBranch.status == "active")
        .where(col(ProjectBranch.archived_at).is_(None))
    )
    if lock:
        statement = statement.with_for_update(read=True)
    return session.exec(statement).first() is not None


def active_project_branch_scopes(session: Session) -> Iterator[uuid.UUID | None]:
    """Yield Main, then every active branch for explicit recovery sweeps.

    This reads only the branch control plane. It never bypasses branch filters
    on project data, and callers must enter each returned scope before reading
    or mutating branch-owned runtime rows.
    """

    yield None
    project_branch_ids = session.exec(
        select(ProjectBranch.id)
        .where(ProjectBranch.status == "active")
        .where(col(ProjectBranch.archived_at).is_(None))
        .order_by(col(ProjectBranch.id))
    ).all()
    yield from project_branch_ids


__all__ = [
    "active_project_branch_scopes",
    "current_project_branch_argument",
    "parse_project_branch_argument",
    "project_branch_is_active",
    "resolve_project_branch_argument",
]
