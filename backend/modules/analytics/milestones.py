"""Report a first-time milestone exactly once per tenant or user."""

from __future__ import annotations

import logging
import threading
import uuid

from sqlalchemy import text

from backend.core.middleware.tenant_context import tenant_scope

logger = logging.getLogger(__name__)

#: Milestones this process already knows were reached. After the first hit
#: per subject, later domain events cost no database round trip.
_reached: set[tuple[uuid.UUID, str]] = set()
_reached_lock = threading.Lock()
_REACHED_CAP = 200_000

_CLAIM_SQL = text(
    "INSERT INTO analytics_milestones (subject_id, milestone, tenant_id) "
    "VALUES (:subject_id, :milestone, :tenant_id) "
    "ON CONFLICT (subject_id, milestone) DO NOTHING RETURNING subject_id"
)


def claim_milestone(*, tenant_id: uuid.UUID, subject_id: uuid.UUID, milestone: str) -> bool:
    """True only for the one caller that records ``milestone`` for ``subject_id``.

    Runs in its own short control transaction, so it does not join the
    caller's transaction or wait on its locks.
    """

    key = (subject_id, milestone)
    with _reached_lock:
        if key in _reached:
            return False
    from backend.core.db.session import get_control_session

    try:
        with tenant_scope(tenant_id), get_control_session() as session:
            created = session.execute(
                _CLAIM_SQL,
                {"subject_id": subject_id, "milestone": milestone, "tenant_id": tenant_id},
            ).first()
            session.commit()
    except Exception:  # noqa: BLE001 -- a missed milestone must not fail the product path
        logger.warning("Could not record analytics milestone %s", milestone, exc_info=True)
        return False
    with _reached_lock:
        if len(_reached) >= _REACHED_CAP:
            _reached.clear()
        _reached.add(key)
    return created is not None


def forget_reached_milestones() -> None:
    """Clear the in-process cache (tests)."""

    with _reached_lock:
        _reached.clear()


__all__ = ["claim_milestone", "forget_reached_milestones"]
