"""Idle API-key revocation sweep."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import func, or_
from sqlalchemy import true as sa_true
from sqlmodel import Session, col, select

from backend.models.access.api_keys import ApiKey
from backend.modules.api_keys.service_types import (
    REVOKED_VERB,
    _key_audit_payload,
    principal_tenant_clause,
)
from backend.modules.events.bus import build_domain_event, publish_and_persist


def revoke_idle_keys(
    session: Session,
    *,
    idle_days: int,
    now: Optional[datetime] = None,
    actor_id: Optional[uuid.UUID] = None,
    principal_tenant_id: Optional[uuid.UUID] = None,
) -> list[ApiKey]:
    """Revoke every active key whose effective last-touch is older
    than ``idle_days`` days.

    "Effective last-touch" is ``COALESCE(last_used_at, created_at)``
    — a key created N days ago that has NEVER been used is just
    as idle as one used N days ago. The COALESCE happens in SQL so
    there's exactly one round-trip regardless of how many keys land
    in the cutoff.

    Already-revoked keys are skipped (their ``revoked_at`` is the
    canonical "this key is dead" signal — overwriting it with a
    fresh idle-revoke timestamp would erase the original revocation
    timeline). Already-expired keys (TTL hit) are
    ALSO skipped: an expired key's ``expires_at`` already encodes
    why it's dead; double-revoking via the idle path would muddle
    the post-mortem story for compliance audits.

    Returns the revoked rows so the admin endpoint can report
    "what just got revoked." Caller owns the transaction commit
    (matches the rest of this module's pattern).

    ``idle_days`` MUST be ``>= 1``. Passing ``0`` or negative would
    revoke every active key on the next tick — almost certainly a
    caller bug worth surfacing loudly rather than silently honoring.
    """
    if idle_days < 1:
        raise ValueError(f"idle_days must be >= 1; got {idle_days}")
    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(days=idle_days)
    effective_last_touch = func.coalesce(ApiKey.last_used_at, ApiKey.created_at)
    # Filter TTL-expired rows in SQL so the sweep doesn't fetch them
    # at all — at scale (large key tables with many expired-but-not-
    # yet-cleaned rows) the savings are real. The boundary semantics
    # stay aligned with :func:`is_expired` because both compare
    # against the same ``now`` value: SQL ``expires_at > now`` is
    # the strict negation of the helper's ``expires_at <= now``.
    #
    # ``with_for_update(skip_locked=True)`` makes concurrent sweeps
    # safe: two cron invocations that fire simultaneously each claim
    # a disjoint subset of idle rows. Without this, both runs would
    # SELECT the same overlapping rows and the second commit would
    # overwrite ``revoked_at`` with a fresher timestamp — corrupting
    # the canonical revocation time. ``skip_locked`` (vs. blocking)
    # means the second run finishes immediately on whatever rows
    # the first run hasn't already claimed; a wedged worker can't
    # block the next tick.
    stmt = (
        select(ApiKey)
        .where(col(ApiKey.revoked_at).is_(None))
        .where(or_(col(ApiKey.expires_at).is_(None), col(ApiKey.expires_at) > now))
        .where(effective_last_touch < cutoff)
        .where(
            principal_tenant_clause(principal_tenant_id)
            if principal_tenant_id is not None
            else sa_true()
        )
        .order_by(col(ApiKey.created_at).asc())
        .with_for_update(skip_locked=True)
    )
    rows = list(session.scalars(stmt).all())
    revoked: list[ApiKey] = []
    for row in rows:
        row.revoked_at = now
        session.add(row)
        revoked.append(row)
    if revoked:
        session.flush()
    # Emit one ``api_key.revoked`` per revoked row with
    # ``reason="idle"`` so SOC2 auditors can distinguish policy-
    # driven sweeps from operator-initiated revocations. Emitted
    # AFTER the flush so the persisted ``revoked_at`` shows up
    # accurately in the payload — without this ordering, the
    # payload would carry the pre-revoke ``None`` for revoked_at,
    # contradicting the actual on-disk state.
    #
    # Per-event flush note: ``publish_and_persist`` flushes each
    # DomainEvent row individually + fires in-process handlers
    # immediately. If event N fails mid-loop, the outer
    # transaction rolls back ALL the row mutations + emitted
    # event rows, but in-process handlers for events 0..N-1
    # have already fired. This matches the existing bus contract
    # documented in :mod:`backend.modules.events.bus` —
    # subscribers must be idempotent. For idle-sweep specifically
    # the rerun semantic is also naturally idempotent (already-
    # revoked rows are skipped on the next tick), so a partial
    # failure self-heals on the next sweep.
    for row in revoked:
        publish_and_persist(
            session,
            build_domain_event(
                actor_id=actor_id,
                verb=REVOKED_VERB,
                tenant_id=row.tenant_id,
                payload={
                    **_key_audit_payload(row),
                    "reason": "idle",
                    "idle_days_threshold": idle_days,
                },
            ),
        )
    return revoked


__all__ = ["revoke_idle_keys"]
