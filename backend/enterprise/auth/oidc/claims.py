"""OIDC claim normalization and sign-in policy gates."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Optional

from sqlmodel import Session, select

from backend.config import settings
from backend.models.access.invitations import PendingUserInvitation

from .types import OIDCRejectionReason, OIDCScopeRejected


def _check_oidc_allowlists(
    userinfo: dict,
    *,
    tenant_config: Optional[object] = None,
    tenant_verified_domains: Optional[set[str]] = None,
) -> Optional[OIDCScopeRejected]:
    """Apply the configured allowlists to the IdP userinfo claims."""
    email = userinfo.get("email", "")
    domain_from_email = email.rsplit("@", 1)[1].lower() if "@" in email else ""

    from backend.enterprise.tenants.oidc_domain_verification import tenant_allowed_domains

    per_tenant_allow = tenant_allowed_domains(tenant_config, tenant_verified_domains)

    if per_tenant_allow is not None:
        if domain_from_email not in per_tenant_allow:
            return OIDCScopeRejected(
                reason=OIDCRejectionReason.EMAIL_DOMAIN_NOT_ALLOWED,
                message=(
                    f"Email domain '{domain_from_email}' is not on the verified "
                    "allowlist for this tenant."
                ),
            )
    elif settings.oidc_allowed_email_domains:
        allowed = {d.strip().lower() for d in settings.oidc_allowed_email_domains if d.strip()}
        if domain_from_email not in allowed:
            return OIDCScopeRejected(
                reason=OIDCRejectionReason.EMAIL_DOMAIN_NOT_ALLOWED,
                message=(
                    f"Email domain '{domain_from_email}' is not permitted for this Lodge instance."
                ),
            )
    if settings.oidc_allowed_google_hd:
        hd = (userinfo.get("hd") or "").lower()
        allowed_hd = {d.strip().lower() for d in settings.oidc_allowed_google_hd if d.strip()}
        if hd not in allowed_hd:
            return OIDCScopeRejected(
                reason=OIDCRejectionReason.GOOGLE_HD_NOT_ALLOWED,
                message=(
                    "Google Workspace domain restriction is in effect; this account "
                    "is not in an allowed Workspace."
                ),
            )
    if settings.oidc_allowed_groups:
        user_groups = _extract_groups(userinfo)
        allowed_groups = _normalize_group_set(settings.oidc_allowed_groups)
        if not user_groups & allowed_groups:
            return OIDCScopeRejected(
                reason=OIDCRejectionReason.GROUP_NOT_ALLOWED,
                message=(
                    "This account is not a member of any group permitted to "
                    "sign in to this Lodge instance."
                ),
            )
    if settings.oidc_require_mfa:
        amr_values = _extract_amr(userinfo)
        accepted = _normalize_group_set(settings.oidc_required_amr_values)
        if not amr_values & accepted:
            return OIDCScopeRejected(
                reason=OIDCRejectionReason.MFA_REQUIRED,
                message=(
                    "This Lodge instance requires multi-factor authentication. "
                    "Sign in again with MFA enabled at your identity provider."
                ),
            )
    return None


def _normalize_claim_to_set(raw: object) -> set[str]:
    if raw is None:
        return set()
    if isinstance(raw, str):
        return {raw} if raw else set()
    if isinstance(raw, list):
        return {str(v) for v in raw if v}
    return set()


def _extract_amr(userinfo: dict) -> set[str]:
    return _normalize_claim_to_set(userinfo.get("amr"))


def _extract_groups(userinfo: dict) -> set[str]:
    return _normalize_claim_to_set(userinfo.get(settings.oidc_groups_claim))


def _normalize_group_set(raw: list[str]) -> set[str]:
    return {g.strip() for g in raw if g.strip()}


def _find_active_invitation(
    session: Session, email: str, tenant_id: Optional[uuid.UUID] = None
) -> Optional[PendingUserInvitation]:
    """Look up an unconsumed, unexpired pending invitation for ``email``.

    The invitation must belong to the tenant the sign-in runs through: a login
    through tenant B's IdP never sees tenant A's invitation, because applying it
    would provision (and possibly make an administrator of) a user in B. A
    deployment-level login (``tenant_id`` None) matches only deployment-level
    (NULL-tenant) invitations, so tenant-addressed invitations are never
    consumed by a login that has no tenant.
    """
    tenant_match = (
        PendingUserInvitation.tenant_id.is_(None)  # type: ignore[union-attr]
        if tenant_id is None
        else PendingUserInvitation.tenant_id == tenant_id
    )
    candidate = session.exec(
        select(PendingUserInvitation).where(
            PendingUserInvitation.email == email.lower(),
            PendingUserInvitation.consumed_at.is_(None),  # type: ignore[union-attr]
            tenant_match,
        )
    ).first()
    if candidate is None:
        return None
    if candidate.expires_at is not None:
        expires = candidate.expires_at
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=timezone.utc)
        if expires < datetime.now(timezone.utc):
            return None
    return candidate


def _compute_admin_from_groups(userinfo: dict) -> Optional[bool]:
    if not settings.oidc_admin_groups:
        return None
    user_groups = _extract_groups(userinfo)
    admin_groups = _normalize_group_set(settings.oidc_admin_groups)
    return bool(user_groups & admin_groups)
