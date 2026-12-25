"""Deliver audit events to configured HTTP webhook destinations.

Delivery is asynchronous and fire-and-forget from the caller's point of
view: `record_event` in `audit_log.py` calls `enqueue_delivery()` which
dispatches a dramatiq task. The task (defined in
`backend/workers/audit/streaming.py`) iterates enabled destinations,
signs the payload with each destination's HMAC secret, POSTs with a
short timeout, and records the outcome on the destination row.

Receivers verify authenticity by computing
`hmac_sha256(secret, body_bytes)` and comparing the hex digest against
the `X-Lodge-Signature` header using a constant-time comparison.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
from typing import TYPE_CHECKING, Any

from sqlmodel import Session, select
from sqlmodel.sql.expression import SelectOfScalar

from backend.core.enterprise_hooks import audit_destinations_entitled

if TYPE_CHECKING:
    from backend.models.audit.destinations import AuditDestination

logger = logging.getLogger(__name__)

SIGNATURE_HEADER = "X-Lodge-Signature"
EVENT_HEADER = "X-Lodge-Event"
DELIVERY_TIMEOUT_SECONDS = 10


def sign_payload(secret: str, body: bytes) -> str:
    """Compute the HMAC-SHA256 hex digest for an audit payload.

    Returns the hex string without any `sha256=` prefix. Receivers should
    use `hmac.compare_digest` to verify rather than a naive `==`.
    """
    mac = hmac.new(secret.encode("utf-8"), body, hashlib.sha256)
    return mac.hexdigest()


def verify_signature(secret: str, body: bytes, provided: str) -> bool:
    """Constant-time signature verification.

    Exposed here mostly for test use and documentation — production
    receivers do their own HMAC check against whatever HTTP framework
    they're using.
    """
    expected = sign_payload(secret, body)
    return hmac.compare_digest(expected, provided)


def build_payload(
    *,
    event_id: str,
    event_type: str,
    outcome: str,
    created_at: str,
    actor_user_id: str | None,
    actor_email: str | None,
    target_type: str | None,
    target_id: str | None,
    ip_address: str | None,
    details: dict[str, Any],
) -> dict[str, Any]:
    """Return the JSON payload shape for a single audit event delivery."""
    return {
        "id": event_id,
        "event_type": event_type,
        "outcome": outcome,
        "created_at": created_at,
        "actor": {
            "user_id": actor_user_id,
            "email": actor_email,
        },
        "target": {
            "type": target_type,
            "id": target_id,
        },
        "ip_address": ip_address,
        "details": details,
    }


def enqueue_delivery(event_id: str, session: Session) -> None:
    """Enqueue a dramatiq task to deliver the event to every enabled destination.

    ``session`` is the writer's session, after the event committed; it reads
    whether any destination this writer can see is enabled. With none, there
    is nothing to deliver and no message is queued: the committed audit row is
    the record, and the queue message is only the delivery attempt.

    Imports the actor lazily so the audit_log module (which imports
    this function) doesn't depend on the worker module being loadable
    in test contexts.

    Never raises: enqueue failures are logged and swallowed so an
    unhealthy dramatiq broker never blocks the primary write.
    """
    try:
        # Broker-traffic saving only; the authoritative plan and destination
        # checks live in the deliver_event actor (which also covers messages
        # queued before a plan change or a destination being disabled).
        if not audit_destinations_entitled() or not _any_destination_enabled(session):
            return
        from backend.workers.audit.streaming import deliver_event

        deliver_event.send(event_id)
    except Exception:
        logger.exception("Failed to enqueue audit event delivery for event_id=%s", event_id)


def enabled_destinations(
    *,
    event_tenant_id: Any = None,
    filter_by_tenant: bool = False,
) -> SelectOfScalar[AuditDestination]:
    """The destinations an event is delivered to; the actor and the enqueue gate share it."""
    from sqlmodel import col

    from backend.models.audit.destinations import AuditDestination

    stmt = select(AuditDestination).where(AuditDestination.enabled == True)  # noqa: E712
    if filter_by_tenant:
        if event_tenant_id is None:
            stmt = stmt.where(col(AuditDestination.tenant_id).is_(None))
        else:
            stmt = stmt.where(col(AuditDestination.tenant_id) == event_tenant_id)
    return stmt


def _any_destination_enabled(session: Session) -> bool:
    # A savepoint, because this reads on the caller's session: a failed
    # statement must not leave the caller's transaction aborted.
    with session.begin_nested():
        return session.exec(enabled_destinations().limit(1)).first() is not None
