"""Grants: authorization codes, token issuance, refresh rotation and revocation.

An access token is an API key: ``exk_...``, bound to the approving person,
limited to the grant's scopes, expiring after an hour. A tenant-wide grant's
key carries no project allowlist, so it reaches exactly the projects the
person can open in their tenant, with their permissions. A project-limited
grant's key is confined to that one project. It is issued and revoked through
the API-key service, so the existing ``api_key.issued`` / ``api_key.revoked``
events audit every token, and the request path enforces it exactly like a key
issued in Admin > API Keys.

Refresh tokens rotate on every use. A refresh token presented a second time,
or an authorization code redeemed twice, means a copy leaked, so the grant
and its current access key are revoked (OAuth 2.1 section 4.3.1). Revoking
the grant's current key anywhere else (Admin > API Keys) also ends the
grant: the next refresh is refused instead of quietly minting a new key.
"""

from __future__ import annotations

import hmac
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlmodel import Session, select

from backend.api.deps import verify_project_access
from backend.api.oauth.authorization_request import (
    PKCE_ALPHABET,
    AuthorizationRequest,
    ordered_subset,
    s256_challenge,
)
from backend.api.oauth.config import (
    ACCESS_TOKEN_LIFETIME,
    AUTHORIZATION_CODE_LIFETIME,
    REFRESH_TOKEN_LIFETIME,
    resource_matches,
)
from backend.api.oauth.errors import OAuthError
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id, tenant_scope
from backend.core.security.tokens import generate_plaintext, hash_token
from backend.models.access.api_keys import ApiKey
from backend.models.access.oauth import OAuthClient, OAuthGrant, OAuthRefreshToken
from backend.models.access.users import User, belongs_to
from backend.models.tenants.tenants import Tenant
from backend.modules.analytics import events as analytics_events
from backend.modules.api_keys import ApiKeyNotFoundError, issue_api_key, revoke_api_key


@dataclass(frozen=True)
class IssuedTokens:
    access_token: str
    refresh_token: str
    expires_in: int
    scopes: tuple[str, ...]

    def body(self) -> dict[str, object]:
        return {
            "access_token": self.access_token,
            "token_type": "Bearer",
            "expires_in": self.expires_in,
            "refresh_token": self.refresh_token,
            "scope": " ".join(self.scopes),
        }


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def _invalid_grant(description: str) -> OAuthError:
    return OAuthError("invalid_grant", description)


def create_grant(
    session: Session,
    *,
    request: AuthorizationRequest,
    client: OAuthClient,
    user_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID | None,
    scopes: tuple[str, ...],
) -> str:
    """Record an approved request and return its one-time authorization code.

    ``project_id`` None approves the whole of ``tenant_id``, the organization
    the person was working in when they approved. The ``OAuthGrant``
    before-insert hook refuses one they do not belong to, and stamps a
    project-limited grant with its project's tenant instead.
    """

    code = generate_plaintext(prefix="lac_", random_bytes=32)
    grant = OAuthGrant(
        tenant_id=tenant_id,
        client_pk=client.id,
        user_id=user_id,
        project_id=project_id,
        scopes=list(scopes),
        resource=request.resource,
        redirect_uri=request.redirect_uri,
        code_hash=hash_token(code),
        code_challenge=request.code_challenge,
        code_expires_at=_now() + AUTHORIZATION_CODE_LIFETIME,
    )
    session.add(grant)
    session.flush()
    return code


def revoke_grant(
    session: Session, grant: OAuthGrant, *, reason: str, actor_id: uuid.UUID | None
) -> None:
    """End a grant: no refresh succeeds and its current access key stops working."""

    if grant.revoked_at is None:
        grant.revoked_at = _now()
        grant.revoked_reason = reason
        session.add(grant)
    if grant.access_key_id is not None:
        _revoke_key(session, grant.access_key_id, actor_id)
    session.flush()


def _pkce_matches(verifier: str, challenge: str) -> bool:
    if not 43 <= len(verifier) <= 128 or not set(verifier) <= PKCE_ALPHABET:
        return False
    return hmac.compare_digest(s256_challenge(verifier), challenge)


def _revoke_key(session: Session, key_id: uuid.UUID, actor_id: uuid.UUID | None) -> None:
    """Revoke an access key; one that is already revoked is the state wanted."""

    try:
        revoke_api_key(session, key_id=key_id, actor_id=actor_id)
    except ApiKeyNotFoundError:
        pass


def _link_successor(session: Session, key_id: uuid.UUID, successor_id: uuid.UUID) -> None:
    """Record a refresh as a rotation: the old access key answers through the new one.

    Agent work started with a connection records the access key it used (the
    API-key origin). Without the link, the hourly refresh would revoke that key
    with no successor and strand the work's merge check (``merge_grant``), even
    though the connection still holds ``merge:branches``.
    """

    previous = session.get(ApiKey, key_id)
    if previous is not None and previous.successor_id is None:
        previous.successor_id = successor_id
        session.add(previous)


def _acting_tenant(session: Session, grant: OAuthGrant, user: User) -> uuid.UUID | None:
    """The organization the connection acts in: the grant's, while the person belongs to it.

    Otherwise the account's home organization. A system administrator has none and
    keeps that authority, whichever organization's project they approved.
    """

    if user.is_admin and user.tenant_id is None:
        return None
    if grant.tenant_id is not None and belongs_to(session, user, grant.tenant_id):
        return grant.tenant_id
    return user.tenant_id


def _live_principal(session: Session, grant: OAuthGrant) -> tuple[User, uuid.UUID | None]:
    """The approving person, still active and within the grant's reach, and their organization.

    A tenant-wide grant needs the person to still belong to the grant's tenant,
    and that tenant to be active. A project-limited grant needs the person to
    still be able to open the project.
    """

    user = session.get(User, grant.user_id)
    if user is None or not user.is_active:
        raise _invalid_grant("The Lodge account behind this connection is no longer active")
    if grant.project_id is None:
        _require_tenant_member(session, grant, user)
        return user, grant.tenant_id
    acting_tenant = _acting_tenant(session, grant, user)
    principal = AuthUser(
        user_id=str(user.id),
        email=user.email,
        display_name=user.display_name or user.email,
        is_admin=bool(user.is_admin) and acting_tenant == user.tenant_id,
        tenant_id=acting_tenant,
    )
    try:
        verify_project_access(session, grant.project_id, principal, capability="project.read")
    except HTTPException as exc:
        raise _invalid_grant("The Lodge account can no longer open this project") from exc
    return user, acting_tenant


def _require_tenant_member(session: Session, grant: OAuthGrant, user: User) -> None:
    if grant.tenant_id is None or not belongs_to(session, user, grant.tenant_id):
        raise _invalid_grant("The Lodge account no longer belongs to this organization")
    tenant = session.get(Tenant, grant.tenant_id)
    if tenant is None or tenant.status != "active":
        raise _invalid_grant("This organization is not active in Lodge")


def _issue_tokens(
    session: Session,
    grant: OAuthGrant,
    client: OAuthClient,
    scopes: tuple[str, ...],
) -> IssuedTokens:
    # Project admission can bind the HTTP tenant. Keep that read's binding
    # local so flushing legacy rows retains the token request's original scope.
    # New rows still carry the tenant established by the admitted authority.
    with tenant_scope(get_tenant_id()):
        user, acting_tenant = _live_principal(session, grant)
        authorized_tenant = get_tenant_id()
        refresh_tenant = grant.tenant_id if grant.tenant_id is not None else authorized_tenant
    previous_key_id = grant.access_key_id
    issued = issue_api_key(
        session,
        name=f"MCP: {client.client_name}"[:128],
        created_by=user.id,
        user_id=user.id,
        tenant_id=acting_tenant,
        expires_at=_now() + ACCESS_TOKEN_LIFETIME,
        scopes=sorted(scopes),
        project_ids=None if grant.project_id is None else [grant.project_id],
    )
    grant.access_key_id = issued.id
    session.add(grant)
    if previous_key_id is not None:
        _link_successor(session, previous_key_id, issued.id)
        _revoke_key(session, previous_key_id, user.id)
    refresh_token = generate_plaintext(prefix="lrt_", random_bytes=32)
    session.add(
        OAuthRefreshToken(
            tenant_id=refresh_tenant,
            grant_id=grant.id,
            token_hash=hash_token(refresh_token),
            expires_at=_now() + REFRESH_TOKEN_LIFETIME,
        )
    )
    session.flush()
    return IssuedTokens(
        access_token=issued.plaintext,
        refresh_token=refresh_token,
        expires_in=int(ACCESS_TOKEN_LIFETIME.total_seconds()),
        scopes=scopes,
    )


def _check_resource(grant: OAuthGrant, resource: str | None) -> None:
    if resource is not None and not resource_matches(resource):
        raise OAuthError("invalid_target", "resource must name this Lodge MCP endpoint")
    if resource is not None and resource.rstrip("/") != grant.resource.rstrip("/"):
        raise OAuthError("invalid_target", "resource does not match the approved resource")


def exchange_code(
    session: Session,
    client: OAuthClient,
    *,
    code: str | None,
    redirect_uri: str | None,
    code_verifier: str | None,
    resource: str | None,
) -> IssuedTokens:
    if not code or not code_verifier:
        raise OAuthError("invalid_request", "code and code_verifier are required")
    grant = session.scalars(
        select(OAuthGrant).where(OAuthGrant.code_hash == hash_token(code)).with_for_update()
    ).first()
    if grant is None or grant.client_pk != client.id:
        raise _invalid_grant("The authorization code is not valid")
    if grant.code_used_at is not None:
        revoke_grant(session, grant, reason="code_reused", actor_id=None)
        session.commit()
        raise _invalid_grant("The authorization code was already used; the connection is revoked")
    if grant.revoked_at is not None or _aware(grant.code_expires_at) <= _now():
        raise _invalid_grant("The authorization code expired")
    if redirect_uri != grant.redirect_uri:
        raise _invalid_grant("redirect_uri does not match the authorization request")
    if not _pkce_matches(code_verifier, grant.code_challenge):
        raise _invalid_grant("code_verifier does not match the code challenge")
    _check_resource(grant, resource)
    grant.code_used_at = _now()
    session.add(grant)
    issued = _issue_tokens(session, grant, client, tuple(grant.scopes))
    analytics_events.mcp_connected(
        tenant_id=grant.tenant_id, user_id=grant.user_id, session=session
    )
    return issued


def refresh(
    session: Session,
    client: OAuthClient,
    *,
    refresh_token: str | None,
    scope: str | None,
    resource: str | None,
) -> IssuedTokens:
    if not refresh_token:
        raise OAuthError("invalid_request", "refresh_token is required")
    token = session.scalars(
        select(OAuthRefreshToken)
        .where(OAuthRefreshToken.token_hash == hash_token(refresh_token))
        .with_for_update()
    ).first()
    grant = session.get(OAuthGrant, token.grant_id) if token is not None else None
    if token is None or grant is None or grant.client_pk != client.id:
        raise _invalid_grant("The refresh token is not valid")
    if token.used_at is not None:
        revoke_grant(session, grant, reason="refresh_reused", actor_id=None)
        session.commit()
        raise _invalid_grant("The refresh token was already used; the connection is revoked")
    if grant.revoked_at is not None or _aware(token.expires_at) <= _now():
        raise _invalid_grant("The connection expired or was revoked")
    current_key = session.get(ApiKey, grant.access_key_id) if grant.access_key_id else None
    if current_key is None or current_key.revoked_at is not None:
        revoke_grant(session, grant, reason="access_key_revoked", actor_id=None)
        session.commit()
        raise _invalid_grant("The connection's access key was revoked in Lodge")
    _check_resource(grant, resource)
    scopes = tuple(grant.scopes)
    if scope is not None and scope.strip():
        requested = set(scope.split())
        if not requested <= set(grant.scopes):
            raise OAuthError("invalid_scope", "A refresh cannot add scopes to the approval")
        scopes = ordered_subset(requested, grant.scopes)
    token.used_at = _now()
    session.add(token)
    return _issue_tokens(session, grant, client, scopes)


def revoke_token(session: Session, client: OAuthClient, token: str | None) -> None:
    """RFC 7009: revoke the grant behind a refresh or access token of this client.

    Unknown tokens, and tokens of other clients, are ignored without saying so.
    """

    if not token or len(token) > 256:
        return
    digest = hash_token(token)
    grant: OAuthGrant | None = None
    if token.startswith("lrt_"):
        row = session.scalars(
            select(OAuthRefreshToken).where(OAuthRefreshToken.token_hash == digest)
        ).first()
        grant = session.get(OAuthGrant, row.grant_id) if row is not None else None
    elif token.startswith("exk_"):
        key = session.scalars(select(ApiKey).where(ApiKey.key_hash == digest)).first()
        if key is not None:
            grant = session.scalars(
                select(OAuthGrant).where(OAuthGrant.access_key_id == key.id)
            ).first()
    if grant is None or grant.client_pk != client.id:
        return
    revoke_grant(session, grant, reason="client_revoked", actor_id=None)


__all__ = [
    "IssuedTokens",
    "create_grant",
    "exchange_code",
    "refresh",
    "revoke_grant",
    "revoke_token",
]
