"""Cross-tenant data sharing service.

Public surface:

* :func:`grant_share` — owner-tenant grants recipient-tenant
  read access to one asset. Idempotent on an existing live grant
  (returns the existing row); collides on a soft-revoked row by
  re-activating it (clears ``revoked_at``).
* :func:`revoke_share` — soft-revoke (stamps ``revoked_at``).
  Idempotent: revoking a missing or already-revoked row is a
  no-op (returns ``False``).
* :func:`can_read_via_share` — pure boolean check used by future
  read-path integrations. Fails closed: any database error
  returns False rather than potentially leaking cross-tenant
  data on degraded infrastructure.
* :func:`list_shares_granted_by` / :func:`list_shares_received_by`
  — admin reporting. Returns active (non-revoked) rows only by
  default; ``include_revoked=True`` for audit views.

**Anti-self-share guard**: a tenant cannot grant a share to
itself. The check is in :func:`grant_share` rather than at the
DB level so the error is typed
(:class:`InvalidShareError`) instead of an opaque
IntegrityError.

**Caller-owns-transaction**: helpers ``flush()`` so unique-
constraint violations surface here, never ``commit()``. The API
layer commits after audit emission.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Optional

from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlmodel import Session, col, select

from backend.models.base import utcnow
from backend.models.tenants.share_agreements import TenantShareAgreement
from backend.modules.events.bus import build_domain_event, publish_and_persist

logger = logging.getLogger(__name__)


class TenantShareError(Exception):
    """Base for tenant-share errors."""


class InvalidShareError(TenantShareError):
    """Raised by :func:`grant_share` when the request is malformed
    (self-share, empty asset_kind, etc.). Distinct from
    ``IntegrityError`` so callers can return 400 cleanly."""


@dataclass(frozen=True)
class ShareSummary:
    """Read projection of a TenantShareAgreement row. Stripped of
    PostgreSQL-internal columns so admin tooling consumers see a
    stable shape."""

    id: uuid.UUID
    tenant_owner_id: uuid.UUID
    tenant_recipient_id: uuid.UUID
    asset_kind: str
    asset_id: uuid.UUID
    granted_by_user_id: Optional[uuid.UUID]
    granted_at: datetime
    revoked_at: Optional[datetime]
    revoked_by_user_id: Optional[uuid.UUID]


def _to_summary(row: TenantShareAgreement) -> ShareSummary:
    return ShareSummary(
        id=row.id,
        tenant_owner_id=row.tenant_owner_id,
        tenant_recipient_id=row.tenant_recipient_id,
        asset_kind=row.asset_kind,
        asset_id=row.asset_id,
        granted_by_user_id=row.granted_by_user_id,
        granted_at=row.created_at,
        revoked_at=row.revoked_at,
        revoked_by_user_id=row.revoked_by_user_id,
    )


def _validate(asset_kind: str, owner: uuid.UUID, recipient: uuid.UUID) -> None:
    if not asset_kind or not isinstance(asset_kind, str):
        raise InvalidShareError("asset_kind must be a non-empty string")
    if owner == recipient:
        # Self-shares are conceptually meaningless and would let an
        # admin create unnoticeable "share grants" within their own
        # tenant. Reject loudly at the boundary.
        raise InvalidShareError(f"tenant cannot share assets with itself (both sides = {owner})")


def grant_share(
    session: Session,
    *,
    owner_tenant_id: uuid.UUID,
    recipient_tenant_id: uuid.UUID,
    asset_kind: str,
    asset_id: uuid.UUID,
    actor_id: Optional[uuid.UUID] = None,
) -> ShareSummary:
    """Grant the recipient-tenant read access to one asset.

    Three cases:

    1. No row exists → INSERT a new active row.
    2. A revoked row exists for the same (owner, recipient, kind,
       id) → re-activate it (clear ``revoked_at``, refresh actor).
    3. An active row exists → return it (idempotent grant).

    Audit event ``tenant.share.granted`` emitted on case 1 + 2;
    case 3 is a no-op so no event fires (avoids audit-log noise
    when an automated provisioning system retries).
    """
    _validate(asset_kind, owner_tenant_id, recipient_tenant_id)

    # Look up any row, revoked or not, for this (owner, recipient,
    # kind, id). Active rows are unique via the partial index but
    # multiple revoked rows COULD exist (post a future deactivate
    # hard-delete that we don't currently expose). Pick the most
    # recent ACTIVE row first; fall back to the most recent
    # revoked row that we can re-activate.
    stmt = (
        select(TenantShareAgreement)
        .where(
            TenantShareAgreement.tenant_owner_id == owner_tenant_id,
            TenantShareAgreement.tenant_recipient_id == recipient_tenant_id,
            TenantShareAgreement.asset_kind == asset_kind,
            TenantShareAgreement.asset_id == asset_id,
        )
        .order_by(col(TenantShareAgreement.created_at).desc())
    )
    existing_rows = session.scalars(stmt).all()
    active = next((r for r in existing_rows if r.revoked_at is None), None)
    if active is not None:
        # Idempotent — same grant already live, no event.
        return _to_summary(active)

    revoked = existing_rows[0] if existing_rows else None
    if revoked is not None:
        # Re-activate the soft-revoked row. Preserves the original
        # created_at (the historical first-grant moment) but
        # updates the actor field so audit reflects who performed
        # the re-grant.
        revoked.revoked_at = None
        revoked.revoked_by_user_id = None
        revoked.granted_by_user_id = actor_id
        session.add(revoked)
        session.flush()
        _emit_event(
            session,
            verb="tenant.share.granted",
            row=revoked,
            actor_id=actor_id,
            extra={"reactivated": True},
        )
        return _to_summary(revoked)

    row = TenantShareAgreement(
        tenant_owner_id=owner_tenant_id,
        tenant_recipient_id=recipient_tenant_id,
        asset_kind=asset_kind,
        asset_id=asset_id,
        granted_by_user_id=actor_id,
    )
    session.add(row)
    try:
        session.flush()
    except IntegrityError as exc:
        # Concurrent grant for the same key — the SELECT-then-
        # INSERT race window. Surface as TenantShareError so the
        # API layer maps to 500 rather than a misleading 409.
        raise TenantShareError(
            f"Concurrent grant for ({owner_tenant_id}, {recipient_tenant_id}, "
            f"{asset_kind}, {asset_id}); retry"
        ) from exc

    _emit_event(
        session,
        verb="tenant.share.granted",
        row=row,
        actor_id=actor_id,
        extra={"reactivated": False},
    )
    return _to_summary(row)


def revoke_share(
    session: Session,
    *,
    owner_tenant_id: uuid.UUID,
    recipient_tenant_id: uuid.UUID,
    asset_kind: str,
    asset_id: uuid.UUID,
    actor_id: Optional[uuid.UUID] = None,
) -> bool:
    """Soft-revoke the active grant. Returns True iff a row was
    actually revoked (False on missing or already-revoked).

    Idempotent: a re-revoke is a no-op (returns False) and emits
    no event.
    """
    if not asset_kind or not isinstance(asset_kind, str):
        # Don't run anti-self-share — revoking an in-place
        # historical self-share (if one ever leaked through a bug)
        # should still be possible to clean up.
        raise InvalidShareError("asset_kind must be a non-empty string")
    stmt = select(TenantShareAgreement).where(
        TenantShareAgreement.tenant_owner_id == owner_tenant_id,
        TenantShareAgreement.tenant_recipient_id == recipient_tenant_id,
        TenantShareAgreement.asset_kind == asset_kind,
        TenantShareAgreement.asset_id == asset_id,
        TenantShareAgreement.revoked_at.is_(None),  # type: ignore[union-attr]
    )
    row = session.scalars(stmt).first()
    if row is None:
        return False
    row.revoked_at = utcnow()
    row.revoked_by_user_id = actor_id
    session.add(row)
    session.flush()
    _emit_event(
        session,
        verb="tenant.share.revoked",
        row=row,
        actor_id=actor_id,
    )
    return True


def revoke_share_for_deleted_asset(
    session: Session,
    *,
    asset_kind: str,
    asset_id: uuid.UUID,
    actor_id: Optional[uuid.UUID] = None,
) -> int:
    """Soft-revoke EVERY active share for an asset that's about to
    be deleted.

    Asset-delete handlers call this BEFORE the asset row is
    removed so :func:`can_read_via_share` doesn't keep returning
    True for an orphan. Returns the number of share rows revoked
    (0 when no live shares existed for the asset). Idempotent on
    re-run.

    The ``asset_id`` column on ``tenant_share_agreements`` has no
    FK to the per-kind asset tables (it's polymorphic across 13
    of them), so there's nothing the DB can do here automatically
    — application-layer revocation is the only mechanism.

    Wiring this into the per-kind asset delete handlers is per-
    endpoint follow-on work; this helper is the contract that
    follow-on PRs target.
    """
    if not asset_kind or not isinstance(asset_kind, str):
        raise InvalidShareError("asset_kind must be a non-empty string")
    stmt = select(TenantShareAgreement).where(
        TenantShareAgreement.asset_kind == asset_kind,
        TenantShareAgreement.asset_id == asset_id,
        col(TenantShareAgreement.revoked_at).is_(None),
    )
    rows = list(session.scalars(stmt).all())
    if not rows:
        return 0
    now = utcnow()
    for row in rows:
        row.revoked_at = now
        row.revoked_by_user_id = actor_id
        session.add(row)
    session.flush()
    for row in rows:
        _emit_event(
            session,
            verb="tenant.share.revoked",
            row=row,
            actor_id=actor_id,
            extra={"reason": "asset_deleted"},
        )
    return len(rows)


def can_read_via_share(
    session: Session,
    *,
    recipient_tenant_id: uuid.UUID,
    asset_kind: str,
    asset_id: uuid.UUID,
) -> bool:
    """Pure-function read-gate. ``True`` iff a live (non-revoked)
    grant exists for this recipient + asset.

    **Fail closed**: any DB error returns False rather than
    raising. Read-path callers gate on this, so an exception
    would either crash the request or — worse — be caught by a
    bare ``except`` and treated as "no access" anyway. Returning
    False on error makes the failure behavior explicit and
    auditable (the WARNING log line surfaces the underlying
    issue without crashing).

    Owner-tenant access (i.e., reading your own asset) is NOT
    handled here. Callers compose ``tenant_id == asset.tenant_id
    OR can_read_via_share(...)`` — the share helper only knows
    about cross-tenant grants.
    """
    if not asset_kind or not isinstance(asset_kind, str):
        return False
    try:
        stmt = select(TenantShareAgreement).where(
            TenantShareAgreement.tenant_recipient_id == recipient_tenant_id,
            TenantShareAgreement.asset_kind == asset_kind,
            TenantShareAgreement.asset_id == asset_id,
            TenantShareAgreement.revoked_at.is_(None),  # type: ignore[union-attr]
        )
        return session.scalars(stmt).first() is not None
    except SQLAlchemyError as exc:
        logger.warning(
            "can_read_via_share: DB error checking share (recipient=%s kind=%s id=%s): %s",
            recipient_tenant_id,
            asset_kind,
            asset_id,
            type(exc).__name__,
        )
        return False


def list_shares_granted_by(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    include_revoked: bool = False,
) -> list[ShareSummary]:
    """Shares this tenant has granted to others. Newest-first."""
    stmt = (
        select(TenantShareAgreement)
        .where(TenantShareAgreement.tenant_owner_id == tenant_id)
        .order_by(col(TenantShareAgreement.created_at).desc())
    )
    if not include_revoked:
        stmt = stmt.where(
            TenantShareAgreement.revoked_at.is_(None)  # type: ignore[union-attr]
        )
    return [_to_summary(r) for r in session.scalars(stmt).all()]


def list_shares_received_by(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    include_revoked: bool = False,
) -> list[ShareSummary]:
    """Shares this tenant has received from others. Newest-first."""
    stmt = (
        select(TenantShareAgreement)
        .where(TenantShareAgreement.tenant_recipient_id == tenant_id)
        .order_by(col(TenantShareAgreement.created_at).desc())
    )
    if not include_revoked:
        stmt = stmt.where(
            TenantShareAgreement.revoked_at.is_(None)  # type: ignore[union-attr]
        )
    return [_to_summary(r) for r in session.scalars(stmt).all()]


def _emit_event(
    session: Session,
    *,
    verb: str,
    row: TenantShareAgreement,
    actor_id: Optional[uuid.UUID],
    extra: Optional[dict] = None,
) -> None:
    """Fire a tenant.share.{granted,revoked} DomainEvent.

    ``tenant_id=None`` on the event row is deliberate: a share
    crosses two tenants (owner + recipient), so neither owns the
    audit row. Setting ``tenant_id`` to either side would imply
    asymmetric ownership of the audit. Both tenants' IDs land in
    the payload so audit consumers see both sides.
    """
    payload: dict = {
        "owner_tenant_id": str(row.tenant_owner_id),
        "recipient_tenant_id": str(row.tenant_recipient_id),
        "asset_kind": row.asset_kind,
        "asset_id": str(row.asset_id),
    }
    if extra:
        payload.update(extra)
    publish_and_persist(
        session,
        build_domain_event(
            verb=verb,
            actor_id=actor_id,
            tenant_id=None,
            payload=payload,
        ),
    )


__all__ = [
    "InvalidShareError",
    "ShareSummary",
    "TenantShareError",
    "can_read_via_share",
    "grant_share",
    "list_shares_granted_by",
    "list_shares_received_by",
    "revoke_share",
    "revoke_share_for_deleted_asset",
]
