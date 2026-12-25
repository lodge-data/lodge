"""CRUD operations for per-tenant OIDC configuration."""

from __future__ import annotations

import uuid
from typing import Optional

from sqlmodel import Session, col, select

from backend.models.tenants.oidc_configs import (
    TenantOidcConfig,
    TenantOidcConfigCreate,
    TenantOidcConfigUpdate,
)

from .cache import _invalidate_by_config_id
from .events import _diff_event_payload, _emit_event, _record_revision, _snapshot_of
from .secrets import encrypt_client_secret


def get_config(session: Session, *, tenant_id: uuid.UUID) -> Optional[TenantOidcConfig]:
    """Return the TenantOidcConfig for ``tenant_id``, or None."""
    return session.scalar(
        select(TenantOidcConfig).where(col(TenantOidcConfig.tenant_id) == tenant_id)
    )


def upsert_config(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    body: TenantOidcConfigCreate,
    actor_id: Optional[uuid.UUID] = None,
) -> TenantOidcConfig:
    """Create or fully replace the OIDC config for ``tenant_id``."""
    existing = get_config(session, tenant_id=tenant_id)
    encrypted_secret = encrypt_client_secret(body.client_secret)
    before = _snapshot_of(existing)

    if existing is not None:
        old_id = existing.id
        existing.provider_url = body.provider_url
        existing.client_id = body.client_id
        existing.client_secret_encrypted = encrypted_secret
        existing.scopes = body.scopes
        existing.provider_name = body.provider_name
        existing.enabled = body.enabled
        existing.allowed_email_domains = body.allowed_email_domains
        existing.auto_create_users = body.auto_create_users
        existing.require_invitation = body.require_invitation
        existing.require_verified_domain = body.require_verified_domain
        session.add(existing)
        session.flush()
        after = _snapshot_of(existing)
        revision = _record_revision(
            session,
            tenant_id=tenant_id,
            config_id=existing.id,
            verb="upsert",
            snapshot=before,
            actor_id=actor_id,
        )
        _emit_event(
            session,
            verb="upserted",
            tenant_id=tenant_id,
            payload=_diff_event_payload(before=before, after=after, revision_id=revision.id),
            actor_id=actor_id,
        )
        session.commit()
        session.refresh(existing)
        _invalidate_by_config_id(old_id)
        return existing

    row = TenantOidcConfig(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        provider_url=body.provider_url,
        client_id=body.client_id,
        client_secret_encrypted=encrypted_secret,
        scopes=body.scopes,
        provider_name=body.provider_name,
        enabled=body.enabled,
        allowed_email_domains=body.allowed_email_domains,
        auto_create_users=body.auto_create_users,
        require_invitation=body.require_invitation,
        require_verified_domain=body.require_verified_domain,
    )
    session.add(row)
    session.flush()
    after = _snapshot_of(row)
    revision = _record_revision(
        session,
        tenant_id=tenant_id,
        config_id=row.id,
        verb="upsert",
        snapshot=None,
        actor_id=actor_id,
    )
    _emit_event(
        session,
        verb="upserted",
        tenant_id=tenant_id,
        payload=_diff_event_payload(before=None, after=after, revision_id=revision.id),
        actor_id=actor_id,
    )
    session.commit()
    session.refresh(row)
    return row


def patch_config(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    body: TenantOidcConfigUpdate,
    actor_id: Optional[uuid.UUID] = None,
) -> Optional[TenantOidcConfig]:
    """Partial update. Returns None if no config exists."""
    existing = get_config(session, tenant_id=tenant_id)
    if existing is None:
        return None
    old_id = existing.id
    before = _snapshot_of(existing)

    if body.provider_url is not None:
        existing.provider_url = body.provider_url
    if body.client_id is not None:
        existing.client_id = body.client_id
    if body.client_secret is not None:
        existing.client_secret_encrypted = encrypt_client_secret(body.client_secret)
    if body.scopes is not None:
        existing.scopes = body.scopes
    if body.provider_name is not None:
        existing.provider_name = body.provider_name
    if body.enabled is not None:
        existing.enabled = body.enabled
    if body.allowed_email_domains is not None:
        existing.allowed_email_domains = body.allowed_email_domains
    if body.auto_create_users is not None:
        existing.auto_create_users = body.auto_create_users
    if body.require_invitation is not None:
        existing.require_invitation = body.require_invitation
    if body.require_verified_domain is not None:
        existing.require_verified_domain = body.require_verified_domain
    session.add(existing)
    session.flush()
    after = _snapshot_of(existing)
    revision = _record_revision(
        session,
        tenant_id=tenant_id,
        config_id=existing.id,
        verb="patch",
        snapshot=before,
        actor_id=actor_id,
    )
    _emit_event(
        session,
        verb="patched",
        tenant_id=tenant_id,
        payload=_diff_event_payload(before=before, after=after, revision_id=revision.id),
        actor_id=actor_id,
    )
    session.commit()
    session.refresh(existing)
    _invalidate_by_config_id(old_id)
    return existing


def delete_config(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    actor_id: Optional[uuid.UUID] = None,
) -> bool:
    """Delete the OIDC config for ``tenant_id``. Returns True if deleted."""
    existing = get_config(session, tenant_id=tenant_id)
    if existing is None:
        return False
    old_id = existing.id
    before = _snapshot_of(existing)
    session.delete(existing)
    session.flush()
    revision = _record_revision(
        session,
        tenant_id=tenant_id,
        config_id=old_id,
        verb="delete",
        snapshot=before,
        actor_id=actor_id,
    )
    _emit_event(
        session,
        verb="deleted",
        tenant_id=tenant_id,
        payload=_diff_event_payload(before=before, after=None, revision_id=revision.id),
        actor_id=actor_id,
    )
    session.commit()
    _invalidate_by_config_id(old_id)
    return True
