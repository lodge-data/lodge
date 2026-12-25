"""Admin endpoints for per-tenant OIDC configuration.

GET    /admin/tenant/oidc-config                          read current config
PUT    /admin/tenant/oidc-config                          create or replace
PATCH  /admin/tenant/oidc-config                          partial update
DELETE /admin/tenant/oidc-config                          remove config

Domain verification + safe rollback:

GET    /admin/tenant/oidc-config/domains                  list verification rows
POST   /admin/tenant/oidc-config/domains/{domain}/challenge   issue/refresh challenge
POST   /admin/tenant/oidc-config/domains/{domain}/verify     run TXT lookup
GET    /admin/tenant/oidc-config/history                  recent revisions
POST   /admin/tenant/oidc-config/rollback/{revision_id}   restore prior snapshot

All endpoints require sysadmin + X-Tenant-Id header.  The
X-Tenant-Id header identifies which tenant to configure;
the admin user need not belong to that tenant.

The ``client_secret`` is write-only: PUT/PATCH accept a
plaintext secret which is Fernet-encrypted before storage.
GET responses never carry the ciphertext — only
``has_client_secret: bool``.
"""

import uuid
from typing import Any, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, status
from pydantic import BaseModel, Field

import backend.enterprise.tenants.oidc_domain_verification as oidc_domain_verification
import backend.enterprise.tenants.oidc_service as oidc_service
from backend.api.auth.tenant_capabilities import (
    require_administrator,
    require_tenant_capability,
)
from backend.api.deps import get_session, require_tenant_context
from backend.core.auth.base import AuthUser
from backend.enterprise.entitlements import require_sso_entitlement
from backend.enterprise.plan_entitlements import require_plan_feature
from backend.models.tenants.oidc_config_revisions import TenantOidcConfigRevisionRead
from backend.models.tenants.oidc_configs import (
    TenantOidcConfigCreate,
    TenantOidcConfigRead,
    TenantOidcConfigUpdate,
)
from backend.models.tenants.oidc_domain_verifications import (
    TenantOidcDomainVerification,
    TenantOidcDomainVerificationRead,
)

router = APIRouter(prefix="/admin/tenant/oidc-config", tags=["admin"])


def _to_read(row) -> TenantOidcConfigRead:
    return TenantOidcConfigRead(
        id=row.id,
        tenant_id=row.tenant_id,
        provider_url=row.provider_url,
        client_id=row.client_id,
        has_client_secret=bool(row.client_secret_encrypted),
        scopes=row.scopes,
        provider_name=row.provider_name,
        enabled=row.enabled,
        allowed_email_domains=row.allowed_email_domains,
        auto_create_users=row.auto_create_users,
        require_invitation=row.require_invitation,
        require_verified_domain=row.require_verified_domain,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _to_verification_read(row: TenantOidcDomainVerification) -> TenantOidcDomainVerificationRead:
    return TenantOidcDomainVerificationRead(
        id=row.id,
        tenant_id=row.tenant_id,
        domain=row.domain,
        status=row.status,  # type: ignore[arg-type]
        challenge_record_name=oidc_domain_verification.challenge_record_name(row.domain),
        challenge_record_value=row.challenge_token,
        last_error=row.last_error,
        verified_at=row.verified_at,
        last_checked_at=row.last_checked_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _to_revision_read(row) -> TenantOidcConfigRevisionRead:
    """Project a revision row's snapshot to the API-safe Read shape.

    The ciphertext column is collapsed to ``has_client_secret: bool``
    so the operator sees whether a secret existed at that point in
    time without ever seeing the ciphertext value.
    """
    snapshot: dict[str, Any] = row.snapshot or {}
    return TenantOidcConfigRevisionRead(
        id=row.id,
        tenant_id=row.tenant_id,
        config_id=row.config_id,
        verb=row.verb,  # type: ignore[arg-type]
        actor_id=row.actor_id,
        created_at=row.created_at,
        provider_url=snapshot.get("provider_url"),
        client_id=snapshot.get("client_id"),
        has_client_secret=bool(snapshot.get("client_secret_encrypted")),
        scopes=snapshot.get("scopes"),
        provider_name=snapshot.get("provider_name"),
        enabled=snapshot.get("enabled"),
        allowed_email_domains=snapshot.get("allowed_email_domains"),
        auto_create_users=snapshot.get("auto_create_users"),
        require_invitation=snapshot.get("require_invitation"),
        require_verified_domain=snapshot.get("require_verified_domain"),
    )


class _ChallengeBody(BaseModel):
    rotate_token: bool = Field(default=False)


@router.get("", response_model=Optional[TenantOidcConfigRead])
def get_oidc_config(
    _user: AuthUser = Depends(require_tenant_capability("tenant.settings.read")),
    tenant_id: uuid.UUID = Depends(require_tenant_context),
):
    """Return the per-tenant OIDC config, or null if not configured."""
    with get_session() as session:
        row = oidc_service.get_config(session, tenant_id=tenant_id)
        if row is None:
            return None
        return _to_read(row)


@router.put("", response_model=TenantOidcConfigRead, status_code=status.HTTP_200_OK)
def put_oidc_config(
    body: TenantOidcConfigCreate,
    user: AuthUser = Depends(require_tenant_capability("tenant.settings.write")),
    _sso: None = Depends(require_sso_entitlement),
    _plan: None = Depends(require_plan_feature("sso")),
    tenant_id: uuid.UUID = Depends(require_tenant_context),
):
    """Create or fully replace the per-tenant OIDC config."""
    require_administrator(user, action="change the SSO configuration")
    with get_session() as session:
        row = oidc_service.upsert_config(
            session, tenant_id=tenant_id, body=body, actor_id=uuid.UUID(user.user_id)
        )
        return _to_read(row)


@router.patch("", response_model=TenantOidcConfigRead)
def patch_oidc_config(
    body: TenantOidcConfigUpdate,
    user: AuthUser = Depends(require_tenant_capability("tenant.settings.write")),
    _sso: None = Depends(require_sso_entitlement),
    _plan: None = Depends(require_plan_feature("sso")),
    tenant_id: uuid.UUID = Depends(require_tenant_context),
):
    """Partially update the per-tenant OIDC config."""
    require_administrator(user, action="change the SSO configuration")
    with get_session() as session:
        row = oidc_service.patch_config(
            session, tenant_id=tenant_id, body=body, actor_id=uuid.UUID(user.user_id)
        )
        if row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="No OIDC config found for this tenant. Use PUT to create one.",
            )
        return _to_read(row)


@router.delete("", status_code=status.HTTP_204_NO_CONTENT)
def delete_oidc_config(
    user: AuthUser = Depends(require_tenant_capability("tenant.settings.write")),
    tenant_id: uuid.UUID = Depends(require_tenant_context),
):
    """Remove the per-tenant OIDC config (falls back to global settings)."""
    require_administrator(user, action="change the SSO configuration")
    with get_session() as session:
        deleted = oidc_service.delete_config(
            session, tenant_id=tenant_id, actor_id=uuid.UUID(user.user_id)
        )
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No OIDC config found for this tenant.",
        )


# ---------------------------------------------------------------------------
# Domain verification
# ---------------------------------------------------------------------------


@router.get("/domains", response_model=list[TenantOidcDomainVerificationRead])
def list_domain_verifications(
    _user: AuthUser = Depends(require_tenant_capability("tenant.settings.read")),
    _sso: None = Depends(require_sso_entitlement),
    _plan: None = Depends(require_plan_feature("sso")),
    tenant_id: uuid.UUID = Depends(require_tenant_context),
):
    """Return one verification row per allowed_email_domains entry.

    Rows are auto-proposed for each domain in the active config that
    has no verification row yet (status='pending'); rows that no
    longer match an entry in the active config are still returned
    so the operator can clean them up explicitly.
    """
    with get_session() as session:
        config = oidc_service.get_config(session, tenant_id=tenant_id)
        active_domains = oidc_domain_verification.parse_allowed_domains(
            config.allowed_email_domains if config else None
        )
        existing_rows = oidc_domain_verification.list_verifications(session, tenant_id=tenant_id)
        by_domain: dict[str, TenantOidcDomainVerification] = {r.domain: r for r in existing_rows}
        # Auto-propose pending rows for any allowed domain that
        # doesn't yet have one, then merge in-memory so we don't
        # need a second list query. ``start_challenge`` re-uses
        # the existing pending row's token. Stale or malformed
        # entries in ``allowed_email_domains`` are skipped silently
        # — they show up in the listing only if a row already
        # exists, so the operator can clean them up via the form.
        for domain in active_domains:
            if domain in by_domain:
                continue
            try:
                created = oidc_domain_verification.start_challenge(
                    session, tenant_id=tenant_id, domain=domain
                )
            except oidc_domain_verification.InvalidDomainError:
                continue
            by_domain[created.domain] = created
        rows = sorted(by_domain.values(), key=lambda r: r.domain)
        return [_to_verification_read(r) for r in rows]


@router.post(
    "/domains/{domain}/challenge",
    response_model=TenantOidcDomainVerificationRead,
)
def start_domain_challenge(
    domain: str,
    body: _ChallengeBody = Body(default_factory=_ChallengeBody),
    user: AuthUser = Depends(require_tenant_capability("tenant.settings.write")),
    _sso: None = Depends(require_sso_entitlement),
    _plan: None = Depends(require_plan_feature("sso")),
    tenant_id: uuid.UUID = Depends(require_tenant_context),
):
    """Issue (or rotate) the challenge token for ``domain``.

    The operator publishes the returned ``challenge_record_value`` as
    a TXT record at ``challenge_record_name`` and then calls the
    /verify endpoint.
    """
    require_administrator(user, action="manage SSO domain verification")
    with get_session() as session:
        try:
            row = oidc_domain_verification.start_challenge(
                session,
                tenant_id=tenant_id,
                domain=domain,
                rotate_token=body.rotate_token,
            )
        except oidc_domain_verification.InvalidDomainError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
            ) from exc
        return _to_verification_read(row)


@router.post(
    "/domains/{domain}/verify",
    response_model=TenantOidcDomainVerificationRead,
)
def verify_domain(
    domain: str,
    user: AuthUser = Depends(require_tenant_capability("tenant.settings.write")),
    _sso: None = Depends(require_sso_entitlement),
    _plan: None = Depends(require_plan_feature("sso")),
    tenant_id: uuid.UUID = Depends(require_tenant_context),
):
    """Run the DNS TXT lookup for ``domain`` and update the row.

    Returns the row with status=verified or status=failed. A 404 is
    returned only when no verification row exists yet (the operator
    must call /challenge first).
    """
    require_administrator(user, action="manage SSO domain verification")
    with get_session() as session:
        try:
            row = oidc_domain_verification.check_challenge(
                session, tenant_id=tenant_id, domain=domain
            )
        except oidc_domain_verification.InvalidDomainError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
            ) from exc
        except LookupError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        return _to_verification_read(row)


# ---------------------------------------------------------------------------
# Revision history + rollback
# ---------------------------------------------------------------------------


@router.get("/history", response_model=list[TenantOidcConfigRevisionRead])
def list_oidc_revisions(
    _user: AuthUser = Depends(require_tenant_capability("tenant.settings.read")),
    tenant_id: uuid.UUID = Depends(require_tenant_context),
    limit: int = 50,
):
    """Return the most recent OIDC config revisions for ``tenant_id``.

    Each row is the *pre-mutation* snapshot captured by the verb
    that created it (upsert/patch/delete/rollback). Rolling back to
    one of these restores the snapshot.
    """
    if limit < 1 or limit > 200:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="limit must be between 1 and 200.",
        )
    with get_session() as session:
        rows = oidc_service.list_revisions(session, tenant_id=tenant_id, limit=limit)
        return [_to_revision_read(r) for r in rows]


@router.post(
    "/rollback/{revision_id}",
    response_model=Optional[TenantOidcConfigRead],
)
def rollback_oidc_config(
    revision_id: uuid.UUID,
    user: AuthUser = Depends(require_tenant_capability("tenant.settings.write")),
    _sso: None = Depends(require_sso_entitlement),
    _plan: None = Depends(require_plan_feature("sso")),
    tenant_id: uuid.UUID = Depends(require_tenant_context),
):
    """Restore the OIDC config to the snapshot in ``revision_id``.

    Cross-tenant probes return 404. A snapshot whose ciphertext can
    no longer be decrypted with the current connector key returns
    409 — the operator must re-enter the secret rather than restoring
    an unreadable one.

    Returns the restored config, or null when the rollback target was
    the empty pre-state (the OIDC config is removed in that case).
    """
    require_administrator(user, action="change the SSO configuration")
    with get_session() as session:
        try:
            row = oidc_service.rollback_to_revision(
                session,
                tenant_id=tenant_id,
                revision_id=revision_id,
                actor_id=uuid.UUID(user.user_id),
            )
        except oidc_service.RevisionNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except oidc_service.RevisionDecryptError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return _to_read(row) if row is not None else None
