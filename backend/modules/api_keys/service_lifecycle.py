"""API-key issue, revoke, and list operations."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Optional

from sqlmodel import Session, col, select

from backend.models.access.api_keys import ApiKey
from backend.modules.api_keys.service_tokens import generate_plaintext, hash_key
from backend.modules.api_keys.service_types import (
    _DISPLAY_PREFIX_LEN,
    ISSUED_VERB,
    REVOKED_VERB,
    SCOPES_CHANGED_VERB,
    ApiKeyNotFoundError,
    IssuedApiKey,
    _key_audit_payload,
    principal_tenant_clause,
)
from backend.modules.events.bus import build_domain_event, publish_and_persist


def issue_api_key(
    session: Session,
    *,
    name: str,
    created_by: uuid.UUID,
    user_id: Optional[uuid.UUID] = None,
    service_account_id: Optional[uuid.UUID] = None,
    tenant_id: Optional[uuid.UUID] = None,
    rate_limit_per_minute: Optional[int] = None,
    max_concurrent_requests: Optional[int] = None,
    expires_at: Optional[datetime] = None,
    scopes: Optional[list[str]] = None,
    project_ids: Optional[list[uuid.UUID]] = None,
) -> IssuedApiKey:
    """Mint a new key row and return the one-time-visible
    plaintext. Caller owns the transaction commit.

    Exactly one of ``user_id`` / ``service_account_id`` MUST be
    set — the XOR CHECK constraint on the table enforces this at
    the schema level, but we reject the ambiguous/empty case
    early so the error surfaces as a clean ValueError rather
    than an IntegrityError at flush time.

    ``name`` is trimmed + bounded to 128 chars at the endpoint;
    we don't re-validate here so caller errors aren't silently
    normalized. ``rate_limit_per_minute`` is passed through from
    the endpoint's validated Pydantic model (bounded 0..10000
    there); NULL disables the per-key cap. ``max_concurrent_requests``
    bounds the key's own admission lane; NULL takes the tenant plan's
    per-key ceiling.

    ``expires_at`` is an optional hard cutoff. NULL preserves
    the original behavior (key lives until manually revoked). A
    timestamp in the past is rejected at the boundary — issuing
    a pre-expired key is a caller error worth surfacing loudly
    rather than silently accepting an immediately-dead row.

    ``scopes`` is the per-key scope matrix and ``project_ids``
    confines the key to an explicit project list; NULL leaves it as
    wide as the owning principal. Both default to the historical
    grant (no scopes, every project) so existing callers are
    unchanged. See ``ApiKey.project_ids``.
    """
    if (user_id is None) == (service_account_id is None):
        raise ValueError("issue_api_key requires exactly one of user_id / service_account_id")
    if expires_at is not None:
        # Coerce naive timestamps to UTC so the validation matches
        # the verify path's comparison semantics.
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if expires_at <= datetime.now(timezone.utc):
            raise ValueError("expires_at must be in the future")
    plaintext = generate_plaintext()
    key_prefix = plaintext[:_DISPLAY_PREFIX_LEN]
    row = ApiKey(
        user_id=user_id,
        service_account_id=service_account_id,
        tenant_id=tenant_id,
        name=name,
        key_hash=hash_key(plaintext),
        key_prefix=key_prefix,
        created_by=created_by,
        rate_limit_per_minute=rate_limit_per_minute,
        max_concurrent_requests=max_concurrent_requests,
        expires_at=expires_at,
        scopes=list(scopes or []),
        # JSONB cannot serialize UUID; the read path coerces back.
        project_ids=(None if project_ids is None else [str(p) for p in project_ids]),
    )
    session.add(row)
    session.flush()
    publish_and_persist(
        session,
        build_domain_event(
            actor_id=created_by,
            verb=ISSUED_VERB,
            tenant_id=tenant_id,
            payload=_key_audit_payload(row),
        ),
    )
    return IssuedApiKey(
        id=row.id,
        plaintext=plaintext,
        key_prefix=key_prefix,
        name=row.name,
        user_id=row.user_id,
        service_account_id=row.service_account_id,
        created_at=row.created_at,
    )


def revoke_api_key(
    session: Session,
    *,
    key_id: uuid.UUID,
    user_id: Optional[uuid.UUID] = None,
    actor_id: Optional[uuid.UUID] = None,
) -> ApiKey:
    """Mark a key revoked. ``user_id`` restricts the lookup to
    keys owned by that user — admin callers pass ``None`` to
    revoke any key. Raises :class:`ApiKeyNotFoundError` if the
    key doesn't exist, doesn't match ``user_id`` when set, or
    is already revoked (idempotent-revoke would let an attacker
    confirm which keys existed without seeing the name).

    ``actor_id`` is the user performing the revocation (admin via
    DELETE /api-keys/{id}, or whoever triggered the operation).
    Recorded on the emitted ``api_key.revoked`` DomainEvent for
    SOC2 audit. ``None`` is the explicit "system action" signal —
    a future scheduled-task wrapper for the idle sweep would pass
    None to denote policy-driven revocation.
    """
    stmt = select(ApiKey).where(ApiKey.id == key_id)
    if user_id is not None:
        stmt = stmt.where(ApiKey.user_id == user_id)
    row = session.scalars(stmt).first()
    if row is None or row.revoked_at is not None:
        raise ApiKeyNotFoundError(f"api key {key_id} not found or already revoked")
    row.revoked_at = datetime.now(timezone.utc)
    session.add(row)
    session.flush()
    publish_and_persist(
        session,
        build_domain_event(
            actor_id=actor_id,
            verb=REVOKED_VERB,
            tenant_id=row.tenant_id,
            payload={
                **_key_audit_payload(row),
                "reason": "manual",
            },
        ),
    )
    return row


def update_api_key_scopes(
    session: Session,
    *,
    row: ApiKey,
    scopes: list[str],
    actor_id: Optional[uuid.UUID],
) -> ApiKey:
    """Replace a key's scope list and record the change for audit.

    A grant is an authority change (``merge:branches`` lets the key merge into
    Main), so the event carries the scopes before and after. An unchanged list
    writes no event.
    """
    previous = sorted(row.scopes or [])
    row.scopes = scopes
    session.add(row)
    session.flush()
    if previous != sorted(scopes):
        publish_and_persist(
            session,
            build_domain_event(
                actor_id=actor_id,
                verb=SCOPES_CHANGED_VERB,
                tenant_id=row.tenant_id,
                payload={**_key_audit_payload(row), "previous_scopes": previous},
            ),
        )
    return row


def list_api_keys(
    session: Session,
    *,
    user_id: Optional[uuid.UUID] = None,
    service_account_id: Optional[uuid.UUID] = None,
    include_revoked: bool = False,
    principal_tenant_id: Optional[uuid.UUID] = None,
) -> list[ApiKey]:
    """Return keys in newest-first order.

    ``user_id`` / ``service_account_id`` scope to one principal
    each. ``None`` on both returns every key (admin view).
    Passing both at once is accepted and AND-combined — useful
    for per-principal admin views that want to verify a key
    belongs to the expected owner.
    """
    stmt = select(ApiKey).order_by(col(ApiKey.created_at).desc())
    if user_id is not None:
        stmt = stmt.where(ApiKey.user_id == user_id)
    if service_account_id is not None:
        stmt = stmt.where(ApiKey.service_account_id == service_account_id)
    if not include_revoked:
        stmt = stmt.where(col(ApiKey.revoked_at).is_(None))
    if principal_tenant_id is not None:
        # A tenant administrator's view.
        stmt = stmt.where(principal_tenant_clause(principal_tenant_id))
    return list(session.scalars(stmt).all())


__all__ = ["issue_api_key", "list_api_keys", "revoke_api_key", "update_api_key_scopes"]
