"""Glossary term review-workflow helpers.

The status field on GlossaryTerm tracks the review state.
This module adds the legal-transitions guard + event emission so
caller code doesn't have to re-implement it.

Transitions:
  - proposed → approved (admin review ok)
  - proposed → deprecated (rejected at review time)
  - approved → deprecated (retire a canonical term)
  - deprecated → approved (reinstate)
  - approved → proposed: NOT allowed (operators use a new term
    instead of pulling a canonical term back into review — avoids
    assets suddenly referencing a proposed term).
  - proposed → proposed, etc.: no-op (returns unchanged row).

Each successful transition emits ``glossary.term.<verb>`` on the
domain-event bus so downstream consumers (activity feed, search
reindexer, notification router) can react without polling the
status column.
"""

from __future__ import annotations

import logging
import uuid
from typing import Optional

from sqlmodel import Session

from backend.models.knowledge.glossary_terms import GlossaryTerm
from backend.modules.glossary.service import (
    TERM_STATUSES,
    UnknownTermStatusError,
    update_term,
)

logger = logging.getLogger(__name__)

# Allowed (from → to) pairs. Used by transition_status to reject
# anything outside the DAG.
_ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    "proposed": frozenset({"approved", "deprecated"}),
    "approved": frozenset({"deprecated"}),
    "deprecated": frozenset({"approved"}),
}

# Transition-to-event-verb map. No-ops (same status) emit nothing.
_VERBS: dict[tuple[str, str], str] = {
    ("proposed", "approved"): "glossary.term.approved",
    ("proposed", "deprecated"): "glossary.term.rejected",
    ("approved", "deprecated"): "glossary.term.deprecated",
    ("deprecated", "approved"): "glossary.term.reinstated",
}


class IllegalStatusTransitionError(ValueError):
    """Raised when a caller tries to move a term to a status that
    the transition DAG forbids."""


def propose_term(
    session: Session,
    *,
    term: str,
    definition: Optional[str] = None,
    project_id: Optional[uuid.UUID] = None,
    parent_id: Optional[uuid.UUID] = None,
    owner_id: Optional[uuid.UUID] = None,
    tenant_id: Optional[uuid.UUID] = None,
) -> GlossaryTerm:
    """Create a term with ``status=proposed`` and fire
    ``glossary.term.proposed``."""
    from backend.modules.glossary.service import create_term

    row = create_term(
        session,
        term=term,
        definition=definition,
        project_id=project_id,
        parent_id=parent_id,
        owner_id=owner_id,
        status="proposed",
        tenant_id=tenant_id,
    )
    _emit(session, row, "glossary.term.proposed")
    return row


def transition_status(
    session: Session,
    term_id: uuid.UUID,
    *,
    new_status: str,
    tenant_id: Optional[uuid.UUID] = None,
) -> Optional[GlossaryTerm]:
    """Move a term to ``new_status`` via an allowed transition.

    Returns the updated row, or ``None`` when no matching term
    exists in the caller's tenant. Raises:
      - :class:`UnknownTermStatusError` on an unrecognized status.
      - :class:`IllegalStatusTransitionError` on a transition that
        isn't in the DAG (e.g., approved → proposed).
    ``new_status`` matching current status is a no-op that returns
    the row unchanged without emitting an event.
    """
    if new_status not in TERM_STATUSES:
        raise UnknownTermStatusError(
            f"Unknown status {new_status!r}. Valid: {', '.join(TERM_STATUSES)}"
        )
    from backend.modules.glossary.service import get_term

    current = get_term(session, term_id, tenant_id=tenant_id)
    if current is None:
        return None
    # Capture the pre-update status before calling update_term —
    # the SQLAlchemy identity map means current and the row
    # returned by update_term are the same object, so reading
    # current.status after the update would see the new value.
    current_status = current.status
    if current_status == new_status:
        return current
    allowed = _ALLOWED_TRANSITIONS.get(current_status, frozenset())
    if new_status not in allowed:
        raise IllegalStatusTransitionError(
            f"Cannot move term from {current_status!r} to {new_status!r}. "
            f"Allowed from {current_status!r}: {sorted(allowed) or 'none'}."
        )
    updated = update_term(
        session,
        term_id,
        status=new_status,
        tenant_id=tenant_id,
    )
    if updated is None:
        # Raced against a delete between get_term and update_term.
        return None
    verb = _VERBS.get((current_status, new_status))
    if verb is not None:
        _emit(session, updated, verb)
    return updated


def _emit(session: Session, term: GlossaryTerm, verb: str) -> None:
    """Fire a domain event for a term-status change. Failures are
    logged and swallowed so a transient bus error never blocks the
    underlying write."""
    try:
        from backend.modules.events import build_domain_event, publish_and_persist

        event = build_domain_event(
            tenant_id=term.tenant_id,
            actor_id=None,
            verb=verb,
            asset_kind=None,
            asset_id=term.id,
            project_id=term.project_id,
            payload={
                "term": term.term,
                "status": term.status,
            },
        )
        publish_and_persist(session, event)
    except Exception:  # noqa: BLE001
        logger.exception("failed to emit %s for term=%s", verb, term.id)
