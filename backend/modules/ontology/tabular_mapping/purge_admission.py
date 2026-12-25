"""How mapping purges and materializations of one tenant take turns.

A purge needs every materialization of its tenant to be finished before it
starts. Its writes stay in its own project and every statement it issues is
filtered to its tenant, so other tenants' runs never conflict with it. Purges
used to wait for every live materialization in every tenant, and nothing made
new claims wait for them, so with a steady stream of runs a purge never found
a gap while a project's materializations ran back to back.

Now a purge that a worker received and refused because a materialization of
its tenant is live makes the tenant's new materialization claims yield
(``BLOCKED_YIELDING_TO_PURGE``). The live runs finish, the last one hands the
purge its turn, and the purge hands the turn back to the yielding runs when it
ends. A purge that was never delivered, or whose deadline has passed, does
not make anything yield.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import ColumnElement, or_
from sqlmodel import Session, col, select

from backend.models.base import utcnow
from backend.models.tables.tabular_ontology_purge import (
    MAPPING_PURGE_STATUSES,
    TabularOntologyMappingPurgeRun,
)

BLOCKED_BEHIND_MATERIALIZATION = "waiting: a materialization holds the tabular admission lock"
BLOCKED_BEHIND_PURGE = "waiting: another mapping purge is running"
BLOCKED_YIELDING_TO_PURGE = "waiting: a mapping purge in this workspace goes first"
#: Materialization refusals that end when a purge of the same tenant ends.
PURGE_REFUSALS = (BLOCKED_BEHIND_PURGE, BLOCKED_YIELDING_TO_PURGE)
#: Purge refusals that end when a materialization or purge of its tenant ends.
PURGE_WAITING_REASONS = (BLOCKED_BEHIND_MATERIALIZATION, BLOCKED_BEHIND_PURGE)

Purge = TabularOntologyMappingPurgeRun


def same_tenant(column: Any, tenant_id: uuid.UUID | None) -> ColumnElement[bool]:
    """``column`` names ``tenant_id``; untenanted rows match only each other."""

    return column.is_(None) if tenant_id is None else column == tenant_id


def live_purge(
    session: Session, *, tenant_id: uuid.UUID | None, exclude: uuid.UUID | None = None
) -> bool:
    query = select(col(Purge.id)).where(
        same_tenant(col(Purge.tenant_id), tenant_id),
        col(Purge.status).in_(MAPPING_PURGE_STATUSES.claimed),
        col(Purge.lease_expires_at) >= utcnow(),
    )
    if exclude is not None:
        query = query.where(col(Purge.id) != exclude)
    return _exists(session, query)


def waiting_purge(session: Session, *, tenant_id: uuid.UUID | None) -> bool:
    """Whether a delivered purge of this tenant is waiting for its materializations."""

    return _exists(
        session,
        select(col(Purge.id)).where(*_waiting_for_materializations(tenant_id)),
    )


def oldest_purge_waiter(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    reasons: tuple[str, ...],
    exclude: uuid.UUID | None = None,
) -> TabularOntologyMappingPurgeRun | None:
    """The oldest queued purge of this tenant refused for one of ``reasons``.

    The caller holds the global admission lock, so a refusal racing this read
    has either committed or not yet begun.
    """

    query = select(Purge).where(
        same_tenant(col(Purge.tenant_id), tenant_id),
        col(Purge.status).in_(MAPPING_PURGE_STATUSES.queued),
        col(Purge.lease_token).is_(None),
        col(Purge.cancel_requested_at).is_(None),
        col(Purge.blocked_reason).in_(reasons),
        _before_deadline(),
    )
    if exclude is not None:
        query = query.where(col(Purge.id) != exclude)
    return session.exec(
        query.order_by(col(Purge.created_at), col(Purge.id))
        .with_for_update(skip_locked=True)
        .limit(1)
        .execution_options(include_all_project_branches=True)
    ).first()


def purge_tenant(session: Session, run_id: uuid.UUID) -> uuid.UUID | None:
    return session.exec(
        select(col(Purge.tenant_id))
        .where(col(Purge.id) == run_id)
        .execution_options(include_all_project_branches=True)
    ).first()


def _waiting_for_materializations(tenant_id: uuid.UUID | None) -> tuple[Any, ...]:
    return (
        same_tenant(col(Purge.tenant_id), tenant_id),
        col(Purge.status).in_(MAPPING_PURGE_STATUSES.queued),
        col(Purge.cancel_requested_at).is_(None),
        col(Purge.blocked_reason) == BLOCKED_BEHIND_MATERIALIZATION,
        _before_deadline(),
    )


def _before_deadline() -> ColumnElement[bool]:
    return or_(col(Purge.deadline_at).is_(None), col(Purge.deadline_at) > utcnow())


def _exists(session: Session, query: Any) -> bool:
    return (
        session.exec(query.limit(1).execution_options(include_all_project_branches=True)).first()
        is not None
    )


__all__ = [
    "BLOCKED_BEHIND_MATERIALIZATION",
    "BLOCKED_BEHIND_PURGE",
    "BLOCKED_YIELDING_TO_PURGE",
    "PURGE_REFUSALS",
    "PURGE_WAITING_REASONS",
    "live_purge",
    "oldest_purge_waiter",
    "purge_tenant",
    "same_tenant",
    "waiting_purge",
]
