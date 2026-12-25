"""Audit log service: record user-facing actions for compliance.

Usage from route handlers:

    from backend.core.ops.audit_log import record_event

    record_event(
        session=session,
        event_type="admin.user.delete",
        actor=_admin,
        target_type="user",
        target_id=str(user_id),
        ip_address=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
        details={"email": user.email},
    )

Never include secrets, passwords, bearer tokens, or raw request bodies
in `details`. The audit log is queryable by any admin; treat it as
"who did what" not "what data passed through".
"""

from __future__ import annotations

import logging
import uuid
from typing import Any, Optional

from sqlmodel import Session

from backend.core.auth.base import AuthUser
from backend.models.audit.logs import AuditLog

logger = logging.getLogger(__name__)

_FULL_USER_AGENT_DETAILS_KEY = "_full_user_agent"
_USER_AGENT_PREVIEW_DETAILS_KEY = "_user_agent_preview"


class AuditLogWriteError(RuntimeError):
    """Raised when a required audit event cannot be persisted."""


def _copy_details(details: dict[str, Any]) -> dict[str, Any]:
    """Return an audit details copy without silently shortening values."""

    return dict(details)


def _details_with_full_user_agent(
    details: dict[str, Any],
    *,
    full_user_agent: str,
    preview_user_agent: str,
) -> dict[str, Any]:
    enriched = dict(details)
    enriched[_FULL_USER_AGENT_DETAILS_KEY] = full_user_agent
    enriched[_USER_AGENT_PREVIEW_DETAILS_KEY] = {
        "value": preview_user_agent,
        "truncated": True,
        "original_length": len(full_user_agent),
    }
    return enriched


def record_event(
    *,
    session: Session,
    event_type: str,
    actor: Optional[AuthUser] = None,
    actor_email: Optional[str] = None,
    outcome: str = "success",
    target_type: Optional[str] = None,
    target_id: Optional[str] = None,
    ip_address: Optional[str] = None,
    user_agent: Optional[str] = None,
    details: Optional[dict[str, Any]] = None,
    required: bool = False,
    defer_commit: bool = False,
) -> str | None:
    """Record a single audit event.

    Best-effort by default: if writing to the audit log fails for any
    reason, the error is logged but the calling request continues. Pass
    ``required=True`` for compliance-critical operations where continuing
    without a durable audit row would be a correctness bug.

    When ``defer_commit`` is true, flush the required event in the caller's
    transaction and return its id. The caller must commit and enqueue delivery
    after commit, or roll the transaction back. The chain lock remains held.

    Pass either `actor` (an authenticated AuthUser) or `actor_email`
    (a string for failed-login cases where no user is authenticated).
    """
    if defer_commit and not required:
        raise ValueError("Deferred audit events must be required")
    actor_user_id: Optional[uuid.UUID] = None
    resolved_email: Optional[str] = actor_email
    if actor is not None:
        try:
            actor_user_id = uuid.UUID(actor.user_id)
        except (ValueError, AttributeError):
            actor_user_id = None
        resolved_email = actor.email

    safe_details = _copy_details(details or {})

    # TenantMixin's before_insert hook runs during flush, after the audit hash
    # is computed below. Stamp the ambient tenant now so the persisted payload
    # is byte-identical to the payload that enters the hash chain.
    from backend.core.middleware.tenant_context import get_tenant_id

    # The column is bounded, but audit evidence still needs a full-value
    # path. Store the preview in the column and the full header in details.
    if user_agent is not None and len(user_agent) > 512:
        full_user_agent = user_agent
        user_agent = user_agent[:509] + "..."
        safe_details = _details_with_full_user_agent(
            safe_details,
            full_user_agent=full_user_agent,
            preview_user_agent=user_agent,
        )

    entry = AuditLog(
        actor_user_id=actor_user_id,
        actor_email=resolved_email,
        event_type=event_type,
        outcome=outcome,
        target_type=target_type,
        target_id=target_id,
        ip_address=ip_address,
        user_agent=user_agent,
        details=safe_details,
        tenant_id=get_tenant_id(),
    )
    # Compute prev_hash + row_hash BEFORE commit so the chain
    # lands atomically with the row. Deferred import dodges a
    # circular on app startup (audit_chain imports AuditLog).
    from backend.core.ops.audit_chain import (
        acquire_chain_lock,
        advance_chain_watermark,
        assign_append_timestamp,
        compute_row_hash,
        get_latest_chain_head,
        normalize_row_timestamps_for_hash,
    )

    try:
        # Serialize chain writers across uvicorn workers. The
        # advisory lock releases automatically on commit or
        # rollback below.
        acquire_chain_lock(session)
        # Stamp append time inside the lock so chain order and
        # verification order agree even when multiple writers build
        # AuditLog objects concurrently.
        latest = get_latest_chain_head(session)
        assign_append_timestamp(entry, latest)
        normalize_row_timestamps_for_hash(entry)
        prev_hash = latest.row_hash if latest is not None else None
        entry.prev_hash = prev_hash
        entry.row_hash = compute_row_hash(prev_hash, entry)
        session.add(entry)
        # Bump the singleton watermark so verify_chain can detect
        # tail-truncation later. Held under the same advisory lock
        # the chain reads above; commits atomically with the row.
        advance_chain_watermark(session, entry.row_hash)
        if defer_commit:
            session.flush()
            return str(entry.id)
        session.commit()
        session.refresh(entry)
    except Exception:
        logger.exception(
            "Failed to write audit log entry event_type=%s target=%s",
            event_type,
            target_id,
        )
        session.rollback()
        if required:
            raise AuditLogWriteError(f"required audit log write failed for event_type={event_type}")
        return None

    # Fire-and-forget delivery to any configured external destinations.
    # Enqueue failures are logged inside enqueue_delivery and never
    # propagate — the primary DB write has already succeeded.
    from backend.core.ops.audit_streaming import enqueue_delivery

    enqueue_delivery(str(entry.id), session)
    return None


def record_auth_failure(
    *,
    session: Session,
    event_type: str,
    actor_email: str,
    reason: str,
    ip_address: Optional[str] = None,
    user_agent: Optional[str] = None,
    extra_details: Optional[dict[str, Any]] = None,
) -> None:
    """Record a failed authentication attempt with a structured reason.

    Thin wrapper over :func:`record_event` that pins ``outcome="failure"``
    and ensures every auth-failure row has a ``details["reason"]`` field
    the audit dashboard can filter on. Use for password failures, OIDC
    rejections, MFA failures, etc.
    """
    details = {"reason": reason, **(extra_details or {})}
    record_event(
        session=session,
        event_type=event_type,
        outcome="failure",
        actor_email=actor_email,
        ip_address=ip_address,
        user_agent=user_agent,
        details=details,
    )
