"""API-key rotation and rotation finalization."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlmodel import Session, col, select

from backend.models.access.api_keys import ApiKey
from backend.modules.api_keys.service_tokens import generate_plaintext, hash_key
from backend.modules.api_keys.service_types import (
    _DISPLAY_PREFIX_LEN,
    ROTATED_VERB,
    ROTATION_FINALIZED_VERB,
    ApiKeyAlreadyRotatedError,
    ApiKeyNotFoundError,
    IssuedApiKey,
    _key_audit_payload,
    principal_tenant_clause,
)
from backend.modules.events.bus import build_domain_event, publish_and_persist

_DEFAULT_GRACE_HOURS = 24
_MIN_GRACE_HOURS = 1
_MAX_GRACE_HOURS = 30 * 24  # 30 days


def rotate_api_key(
    session: Session,
    *,
    key_id: uuid.UUID,
    actor_id: uuid.UUID,
    grace_hours: int = _DEFAULT_GRACE_HOURS,
) -> "IssuedApiKey":
    """Rotate ``key_id`` with an overlapping validity window.

    Mints a fresh key inheriting the rotated row's principal,
    scopes, project allowlist, rate limit, and expires_at. Sets the
    rotated row's
    ``successor_id`` and ``rotation_grace_until=now+grace_hours``;
    the rotated key keeps admitting requests until the grace
    elapses, at which point the verify path stops accepting it.

    Operators rotate when a credential leaks (suspected or real)
    or on policy-driven rotation cadences. The overlap lets
    automation update its stored copy of the key WITHOUT a
    coordinated outage — the new key is live the moment rotation
    completes; the old key keeps working until automation has
    rolled.

    Caller owns the transaction commit. Raises
    :class:`ApiKeyNotFoundError` when the key is missing or
    revoked, and :class:`ApiKeyAlreadyRotatedError` when the row
    is already in a rotation chain (rotate the successor instead).
    """
    if grace_hours < _MIN_GRACE_HOURS or grace_hours > _MAX_GRACE_HOURS:
        raise ValueError(f"grace_hours must be between {_MIN_GRACE_HOURS} and {_MAX_GRACE_HOURS}.")
    row = session.scalars(select(ApiKey).where(ApiKey.id == key_id)).first()
    if row is None or row.revoked_at is not None:
        raise ApiKeyNotFoundError(f"api key {key_id} not found or already revoked")
    if row.successor_id is not None:
        raise ApiKeyAlreadyRotatedError(
            f"api key {key_id} is already in a rotation chain (successor {row.successor_id})."
        )

    now = datetime.now(timezone.utc)
    successor_plain = generate_plaintext()
    successor = ApiKey(
        user_id=row.user_id,
        service_account_id=row.service_account_id,
        tenant_id=row.tenant_id,
        # Mark the new key with a rotation suffix so admin listings
        # show "myname (rotated 2026-05-02)" rather than two
        # identically-named rows. Operators can rename later.
        name=f"{row.name} (rotated)",
        key_hash=hash_key(successor_plain),
        key_prefix=successor_plain[:_DISPLAY_PREFIX_LEN],
        created_by=actor_id,
        rate_limit_per_minute=row.rate_limit_per_minute,
        max_concurrent_requests=row.max_concurrent_requests,
        expires_at=row.expires_at,
        scopes=list(row.scopes),
        # Carried, not defaulted: dropping this would silently widen a
        # project-scoped key to every project its principal can reach the
        # first time it is rotated -- a privilege escalation disguised as
        # routine credential hygiene.
        project_ids=(None if row.project_ids is None else list(row.project_ids)),
    )
    session.add(successor)
    session.flush()

    row.successor_id = successor.id
    row.rotation_grace_until = now + timedelta(hours=grace_hours)
    session.add(row)
    session.flush()

    publish_and_persist(
        session,
        build_domain_event(
            actor_id=actor_id,
            verb=ROTATED_VERB,
            tenant_id=row.tenant_id,
            payload={
                **_key_audit_payload(row),
                "successor_id": str(successor.id),
                "successor_key_prefix": successor.key_prefix,
                "grace_until": row.rotation_grace_until.isoformat(),
            },
        ),
    )
    return IssuedApiKey(
        id=successor.id,
        plaintext=successor_plain,
        key_prefix=successor.key_prefix,
        name=successor.name,
        user_id=successor.user_id,
        service_account_id=successor.service_account_id,
        created_at=successor.created_at,
    )


def finalize_expired_rotations(
    session: Session,
    *,
    actor_id: Optional[uuid.UUID] = None,
    principal_tenant_id: Optional[uuid.UUID] = None,
) -> list[uuid.UUID]:
    """Sweep keys whose rotation grace has elapsed: stamp
    ``revoked_at`` so /api-keys listings drop them and emit a
    matching audit event. Verify-path safety doesn't depend on
    this sweep — a missed run only delays the stamp; the runtime
    gate already rejects the keys post-grace.

    Returns the list of key ids whose rows transitioned. ``actor_id``
    is the system principal driving the sweep (typically the
    scheduled-task runner); None marks it as fully system-driven.
    """
    now = datetime.now(timezone.utc)
    stmt = select(ApiKey).where(
        col(ApiKey.revoked_at).is_(None),
        col(ApiKey.rotation_grace_until).is_not(None),
        col(ApiKey.rotation_grace_until) <= now,
    )
    if principal_tenant_id is not None:
        # A tenant administrator finalizes only their own tenant's keys.
        stmt = stmt.where(principal_tenant_clause(principal_tenant_id))
    rows = list(session.scalars(stmt).all())
    finalized: list[uuid.UUID] = []
    for row in rows:
        row.revoked_at = now
        session.add(row)
        publish_and_persist(
            session,
            build_domain_event(
                actor_id=actor_id,
                verb=ROTATION_FINALIZED_VERB,
                tenant_id=row.tenant_id,
                payload={
                    **_key_audit_payload(row),
                    "successor_id": str(row.successor_id) if row.successor_id else None,
                    "reason": "rotation_grace_expired",
                },
            ),
        )
        finalized.append(row.id)
    return finalized


__all__ = ["finalize_expired_rotations", "rotate_api_key"]
