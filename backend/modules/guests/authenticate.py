"""Authenticate one published-app request as a guest.

A published app is opened in one of three ways (``PublicAppScope.mode``):

* ``link``: no credential means the anonymous reader; an optional exchanged
  Lodge-user credential reads as that user;
* ``signed_in``: a token the app owner's identity provider signed. It is
  verified completely (``end_user_auth``), and the guest it names is looked up
  or created in the app's tenant;
* ``guest_link``: a session credential Lodge issued after the guest used a
  single-use link, emailed or issued after Google sign-in. It belongs to one
  app and one guest, and each use keeps it alive (``sessions.extend_session``).
* ``organization``: a credential Lodge issued in exchange for a member's Lodge
  session (``public_apps.viewer_sessions``). It belongs to one app, one member
  of the app's tenant and the one host it was issued on.

Every failure to authenticate is :class:`CredentialRejected`, which the route
turns into the one uniform 401. Once a credential is valid, a guest who may not
read (suspended, or a minor without consent) raises
:class:`~backend.modules.guests.viewer.ViewerRefused`, which names the reason.
"""

from __future__ import annotations

import logging
from dataclasses import replace
from datetime import datetime, timezone

from backend.core.auth.verified_claims import record_issuer_verified_claims
from backend.core.db.session import get_session
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.guests import Guest
from backend.modules.guests.grant_wait import wait_for_guest_grants
from backend.modules.guests.identity import (
    GuestIdentityConflict,
    guest_for_provider_token,
    refuse_or_viewer,
)
from backend.modules.guests.sessions import extend_session, session_for_credential
from backend.modules.guests.viewer import AppViewer
from backend.modules.public_apps import PublicAppScope
from backend.modules.public_apps.access import (
    ACCESS_GUEST_LINK,
    ACCESS_LINK,
    ACCESS_ORGANIZATION,
    ACCESS_SIGNED_IN,
)
from backend.modules.public_apps.end_user_auth import (
    EndUserTokenInvalid,
    bearer_token,
    verify_end_user_token,
)
from backend.modules.public_apps.viewer_sessions import SESSION_PREFIX, organization_viewer

logger = logging.getLogger(__name__)


class CredentialRejected(Exception):
    """No valid credential. ``presented`` says whether one was sent at all."""

    def __init__(self, *, presented: bool) -> None:
        super().__init__("sign in required")
        self.presented = presented


def authenticate_viewer(
    scope: PublicAppScope, authorization: str | None, *, host: str | None = None
) -> AppViewer | None:
    """The verified guest/member, or ``None`` for a link read without a credential.

    ``host`` is the browser-facing host of the request; an organization
    credential is accepted only on the host it was issued on, in any hosted mode.
    Runs on a worker
    thread: a signing-key set may have to be fetched.
    """

    credential = bearer_token(authorization)
    if scope.mode == ACCESS_LINK and credential is None:
        return None
    if not credential:
        raise CredentialRejected(presented=credential is not None)
    if credential.startswith(SESSION_PREFIX):
        return _member_viewer(scope, credential, host)
    if scope.mode == ACCESS_SIGNED_IN:
        return _provider_viewer(scope, credential)
    if scope.mode == ACCESS_GUEST_LINK:
        return _link_viewer(scope, credential)
    if scope.mode == ACCESS_ORGANIZATION:
        return _member_viewer(scope, credential, host)
    raise CredentialRejected(presented=True)


def _provider_viewer(scope: PublicAppScope, token: str) -> AppViewer:
    policy = scope.sign_in
    if policy is None:
        raise CredentialRejected(presented=True)
    try:
        user = verify_end_user_token(policy, token, scope=str(scope.publication_id))
    except EndUserTokenInvalid as exc:
        # The reason names the failed check, never the token or its claims.
        logger.info(
            "public app end-user token refused: publication=%s reason=%s",
            scope.publication_id,
            exc,
        )
        raise CredentialRejected(presented=True) from exc
    try:
        credential_expiry = datetime.fromtimestamp(int(user.token_claims["exp"]), timezone.utc)
    except (ValueError, TypeError, OverflowError, OSError) as exc:
        raise CredentialRejected(presented=True) from exc
    with get_session() as session, tenant_scope(scope.tenant_id):
        # App publishers choose this policy's verification keys. Even matching
        # a tenant's issuer string cannot prove a Lodge account's identity;
        # only the normal Lodge-session exchange may create a User viewer.
        # For publisher-controlled HS256 shared secrets, isolate the identity
        # namespace to this publication and refuse email-based auto-linking to
        # existing invited guests.
        is_shared_secret = policy.key_source == "shared_secret"
        identity_issuer = (
            f"publication:{scope.publication_id}:{policy.issuer}"
            if is_shared_secret
            else policy.issuer
        )
        try:
            guest, grants_stale = guest_for_provider_token(
                session,
                tenant_id=scope.tenant_id,
                issuer=identity_issuer,
                subject=user.subject,
                stored_claims=user.token_claims,
                token_claims=user.token_claims,
                allow_email_link=not is_shared_secret,
            )
        except GuestIdentityConflict as exc:
            raise CredentialRejected(presented=True) from exc
        record_issuer_verified_claims(
            session,
            scope.tenant_id,
            "guest",
            str(guest.id),
            issuer=identity_issuer,
            subject=user.subject,
            claims=user.token_claims,
        )
        session.commit()
        viewer = refuse_or_viewer(
            session,
            guest,
            method="identity_provider",
            scope=str(scope.publication_id),
            subject=user.subject,
            claims=user.claims,
        )
    if grants_stale:
        wait_for_guest_grants(scope.tenant_id, guest.id)
    return replace(
        viewer,
        issuer=policy.issuer,
        credential_expires_at=credential_expiry,
    )


def _link_viewer(scope: PublicAppScope, credential: str) -> AppViewer:
    if scope.app_workspace_id is None:
        raise CredentialRejected(presented=True)
    with get_session() as session, tenant_scope(scope.tenant_id):
        link_session = session_for_credential(
            session, credential=credential, app_workspace_id=scope.app_workspace_id
        )
        guest = session.get(Guest, link_session.guest_id) if link_session else None
        if guest is None or link_session is None:
            raise CredentialRejected(presented=True)
        viewer = refuse_or_viewer(
            session,
            guest,
            method="sign_in_link",
            scope=str(scope.publication_id),
            subject=str(guest.id),
            claims={},
        )
        # Only a guest who may read keeps the session alive.
        held_until = link_session.expires_at
        kept = extend_session(session, link_session)
        if kept is None:
            raise CredentialRejected(presented=True)
        if kept.expires_at != held_until:
            session.commit()
        return replace(viewer, session_id=kept.id, credential_expires_at=kept.expires_at)


def _member_viewer(scope: PublicAppScope, credential: str, host: str | None) -> AppViewer:
    if scope.app_workspace_id is None or scope.tenant_id is None:
        raise CredentialRejected(presented=True)
    with get_session() as session, tenant_scope(scope.tenant_id):
        viewer = organization_viewer(session, scope=scope, credential=credential, host=host)
    if viewer is None:
        raise CredentialRejected(presented=True)
    return viewer


__all__ = ["CredentialRejected", "authenticate_viewer"]
