"""OIDC authentication provider implementation."""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import datetime, timezone
from typing import NoReturn, Optional

from authlib.integrations.starlette_client import OAuth
from sqlmodel import Session, select
from starlette.requests import Request

import backend.core.auth.tokens as tokens
from backend.config import settings
from backend.core.auth.base import AuthProvider, AuthToken, AuthUser
from backend.core.ops.audit_log import record_auth_failure, record_event
from backend.models.access.users import User
from backend.modules.permissions.tenant_roles import sync_tenant_admin_grant

from .claims import (
    _check_oidc_allowlists,
    _compute_admin_from_groups,
    _extract_groups,
    _find_active_invitation,
    _normalize_group_set,
)
from .oauth_client import oauth
from .types import OIDCRejectionReason, OIDCScopeRejected

logger = logging.getLogger(__name__)


def _belongs_to_login_scope(user: User, tenant_id: Optional[uuid.UUID]) -> bool:
    """Whether ``user`` may sign in through the IdP of ``tenant_id``.

    A tenant's IdP is configured by that tenant, so the identities it asserts
    (email, sub) are only trusted for accounts that already belong to the tenant.
    It must never reach a deployment (NULL-tenant) account or another tenant's.
    Deployment-level OIDC (``tenant_id is None``) is unscoped.
    """
    return tenant_id is None or user.tenant_id == tenant_id


class OIDCAuthProvider(AuthProvider):
    def __init__(self, session_factory):
        self._session_factory = session_factory

    def _get_session(self) -> Session:
        return self._session_factory()

    async def authenticate(self, credential: str, secret: str) -> Optional[AuthToken]:
        return None

    async def validate_access_token(self, token: str) -> Optional[AuthUser]:
        token_user = await tokens.validate_access_token(token)
        if token_user is None:
            return None
        if token_user.principal_kind != "user":
            return token_user
        try:
            user_id = uuid.UUID(token_user.user_id)
        except ValueError:
            return None
        return await asyncio.to_thread(self._active_user, user_id)

    def _active_user(self, user_id: uuid.UUID) -> Optional[AuthUser]:
        with self._get_session() as session:
            user = session.get(User, user_id)
            if user is None or not user.is_active:
                return None
            return AuthUser(
                user_id=str(user.id),
                email=user.email,
                display_name=user.display_name,
                is_admin=user.is_admin,
                tenant_id=user.tenant_id,
                force_password_change=bool(user.force_password_change),
            )

    async def refresh(self, refresh_token: str) -> Optional[AuthToken]:
        return await tokens.refresh_token_pair(refresh_token, self._session_factory)

    async def revoke(self, token: str) -> bool:
        return await tokens.revoke(token)

    async def authorize_redirect(self, request: Request):
        """Generate the IdP authorization URL and redirect using global config."""
        redirect_uri = settings.oidc_redirect_uri
        if not redirect_uri:
            redirect_uri = str(request.url_for("oidc_callback"))
        return await oauth.oidc.authorize_redirect(request, redirect_uri)

    async def authorize_redirect_for_tenant(
        self,
        request: Request,
        tenant_id: uuid.UUID,
        tenant_oauth: OAuth,
        *,
        redirect_uri: Optional[str] = None,
    ):
        """Redirect using a per-tenant OAuth client.

        ``redirect_uri`` names the callback on the tenant's custom domain when
        the sign-in started there; otherwise the deployment callback is used.
        """
        if redirect_uri is None:
            redirect_uri = settings.oidc_redirect_uri or str(request.url_for("oidc_callback"))
        request.session["_oidc_tenant_id"] = str(tenant_id)
        return await tenant_oauth.oidc.authorize_redirect(request, redirect_uri)

    def _record_rejection(
        self,
        request: Request,
        email: str,
        external_id: Optional[str],
        userinfo: dict,
        rejection: OIDCScopeRejected,
    ) -> None:
        """Persist a structured ``auth.oidc.rejected`` audit event."""
        client_ip = request.client.host if request.client else None
        user_agent = request.headers.get("user-agent")
        with self._get_session() as session:
            record_auth_failure(
                session=session,
                event_type="auth.oidc.rejected",
                actor_email=email,
                reason=rejection.reason.value,
                ip_address=client_ip,
                user_agent=user_agent,
                extra_details={
                    "external_id": external_id,
                    "hd": userinfo.get("hd"),
                    "groups_claim": settings.oidc_groups_claim,
                    "groups": userinfo.get(settings.oidc_groups_claim),
                    "amr": userinfo.get("amr"),
                },
            )
        logger.warning("OIDC sign-in rejected for %s: %s", email, rejection.reason.value)

    def _sync_admin_role(
        self,
        session: Session,
        user: User,
        userinfo: dict,
        request: Request,
    ) -> None:
        """Sync admin status from configured OIDC admin groups when enabled."""
        should_be_admin = _compute_admin_from_groups(userinfo)
        if should_be_admin is None:
            return
        if user.is_admin == should_be_admin:
            return
        previous = user.is_admin
        user.is_admin = should_be_admin
        # Recomputed from IdP groups on EVERY sign-in, so this is the writer most
        # likely to diverge from the grant if it were left uncoupled.
        sync_tenant_admin_grant(session, user)
        user.updated_at = datetime.now(timezone.utc)
        session.add(user)
        session.commit()

        user_groups = _extract_groups(userinfo)
        admin_groups = _normalize_group_set(settings.oidc_admin_groups)
        client_ip = request.client.host if request.client else None
        user_agent = request.headers.get("user-agent")
        with self._get_session() as audit_session:
            record_event(
                session=audit_session,
                event_type="admin.user.role_sync",
                actor_email=user.email,
                target_type="user",
                target_id=str(user.id),
                ip_address=client_ip,
                user_agent=user_agent,
                details={
                    "previous_is_admin": previous,
                    "new_is_admin": should_be_admin,
                    "source": "oidc_admin_groups",
                    "matched_admin_groups": sorted(user_groups & admin_groups),
                    "user_groups": sorted(user_groups),
                },
            )
        logger.info(
            "OIDC role sync for %s: is_admin %s -> %s",
            user.email,
            previous,
            should_be_admin,
        )

    def _reject_cross_tenant(
        self,
        request: Request,
        email: str,
        external_id: str,
        userinfo: dict,
    ) -> NoReturn:
        """Refuse a tenant IdP sign-in that resolves to an account outside the tenant."""
        rejection = OIDCScopeRejected(
            reason=OIDCRejectionReason.CROSS_TENANT_IDENTITY_CONFLICT,
            message=(
                f"The identity for {email} conflicts with an existing Lodge account "
                "that does not belong to this organization. Contact your administrator."
            ),
        )
        self._record_rejection(request, email, external_id, userinfo, rejection)
        raise rejection

    async def handle_callback(
        self,
        request: Request,
        *,
        tenant_id: Optional[uuid.UUID] = None,
        tenant_oauth: Optional[OAuth] = None,
    ) -> AuthToken:
        """Exchange auth code for tokens, find/create user, issue Lodge JWTs."""
        active_oauth = tenant_oauth or oauth
        token_response = await active_oauth.oidc.authorize_access_token(request)
        userinfo = token_response.get("userinfo", {})

        external_id = userinfo.get("sub")
        email = userinfo.get("email", "")
        name = userinfo.get("name", "")
        if not name:
            given = userinfo.get("given_name", "")
            family = userinfo.get("family_name", "")
            name = f"{given} {family}".strip() or email.split("@")[0]

        if not external_id:
            raise ValueError("OIDC ID token missing 'sub' claim")
        if not email:
            raise ValueError("OIDC ID token missing 'email' claim")
        if not userinfo.get("email_verified", False):
            raise ValueError("OIDC email not verified; cannot link or create user")

        tenant_config = None
        tenant_verified_domains: Optional[set[str]] = None
        if tenant_id is not None:
            from backend.enterprise.tenants.oidc_domain_verification import (
                get_verified_domains,
            )
            from backend.enterprise.tenants.oidc_service import get_config

            with self._get_session() as gate_session:
                tenant_config = get_config(gate_session, tenant_id=tenant_id)
                if tenant_config is not None:
                    tenant_verified_domains = get_verified_domains(
                        gate_session, tenant_id=tenant_id
                    )

        rejection = _check_oidc_allowlists(
            userinfo,
            tenant_config=tenant_config,
            tenant_verified_domains=tenant_verified_domains,
        )
        if rejection is not None:
            self._record_rejection(request, email, external_id, userinfo, rejection)
            raise rejection

        with self._get_session() as session:
            user = session.exec(
                select(User).where(
                    User.auth_provider == "oidc",
                    User.external_id == external_id,
                )
            ).first()
            if user is not None and not _belongs_to_login_scope(user, tenant_id):
                self._reject_cross_tenant(request, email, external_id, userinfo)

            if user is None:
                existing_by_email = session.exec(select(User).where(User.email == email)).first()
                if existing_by_email is not None and not _belongs_to_login_scope(
                    existing_by_email, tenant_id
                ):
                    self._reject_cross_tenant(request, email, external_id, userinfo)
                invitation = (
                    None
                    if existing_by_email is not None
                    else _find_active_invitation(session, email, tenant_id)
                )
                if (
                    existing_by_email is None
                    and invitation is None
                    and (
                        settings.oidc_require_invitation
                        or bool(getattr(tenant_config, "require_invitation", False))
                    )
                ):
                    rejection = OIDCScopeRejected(
                        reason=OIDCRejectionReason.INVITATION_REQUIRED,
                        message=(
                            f"User {email} has no pending invitation. Ask an "
                            "Lodge admin to add you to the invitation list, "
                            "then try again."
                        ),
                    )
                    self._record_rejection(request, email, external_id, userinfo, rejection)
                    raise rejection

                if existing_by_email is not None:
                    if not existing_by_email.is_active:
                        rejection = OIDCScopeRejected(
                            reason=OIDCRejectionReason.USER_DEACTIVATED,
                            message=f"User {email} is deactivated.",
                        )
                        self._record_rejection(request, email, external_id, userinfo, rejection)
                        raise rejection
                    existing_by_email.auth_provider = "oidc"
                    existing_by_email.external_id = external_id
                    existing_by_email.display_name = name
                    existing_by_email.updated_at = datetime.now(timezone.utc)
                    session.add(existing_by_email)
                    session.commit()
                    session.refresh(existing_by_email)
                    user = existing_by_email
                    logger.info("Linked existing user %s to OIDC (sub=%s)", email, external_id)
                elif settings.oidc_auto_create_users or invitation is not None:
                    from sqlalchemy.exc import IntegrityError

                    from backend.models.projects.projects import Project
                    from backend.modules.tenants.limits import (
                        TenantLimitExceededError,
                        ensure_tenant_project_capacity,
                        ensure_tenant_user_capacity,
                    )

                    try:
                        ensure_tenant_user_capacity(session, tenant_id)
                        ensure_tenant_project_capacity(session, tenant_id)
                    except TenantLimitExceededError as exc:
                        rejection = OIDCScopeRejected(
                            reason=OIDCRejectionReason.CAPACITY_LIMIT_EXCEEDED,
                            message=str(exc),
                        )
                        self._record_rejection(
                            request,
                            email,
                            external_id,
                            userinfo,
                            rejection,
                        )
                        raise rejection

                    user = User(
                        email=email,
                        display_name=name,
                        auth_provider="oidc",
                        external_id=external_id,
                        is_active=True,
                        is_admin=bool(invitation and invitation.is_admin_on_first_login),
                        tenant_id=tenant_id,
                    )
                    session.add(user)
                    try:
                        session.flush()
                        # Invitation-based admin provisioning is a SECOND way this
                        # module creates a tenant admin, and it is the one that runs
                        # when LODGE_OIDC_ADMIN_GROUPS is unset -- exactly the
                        # deployments that use invitations. _sync_admin_role returns
                        # early in that case, so without this the grant is never
                        # created for them.
                        sync_tenant_admin_grant(session, user)
                    except IntegrityError:
                        session.rollback()
                        raise OIDCScopeRejected(
                            reason=OIDCRejectionReason.AUTO_CREATE_DISABLED,
                            message=(
                                f"User {email} is being provisioned by another "
                                "concurrent sign-in. Please retry in a moment."
                            ),
                        )

                    if invitation is not None:
                        invitation.consumed_at = datetime.now(timezone.utc)
                        invitation.consumed_by_user_id = user.id
                        session.add(invitation)
                        logger.info(
                            "Consumed invitation %s for new OIDC user %s",
                            invitation.id,
                            email,
                        )

                    project = Project(
                        name="My Project",
                        description="Default project",
                        owner_id=user.id,
                        tenant_id=tenant_id,
                    )
                    session.add(project)
                    session.commit()
                    session.refresh(user)
                    logger.info(
                        "Created OIDC user %s (sub=%s) with default project",
                        email,
                        external_id,
                    )
                else:
                    rejection = OIDCScopeRejected(
                        reason=OIDCRejectionReason.AUTO_CREATE_DISABLED,
                        message=(
                            f"User {email} is not provisioned and automatic "
                            "user creation is disabled on this Lodge instance."
                        ),
                    )
                    self._record_rejection(request, email, external_id, userinfo, rejection)
                    raise rejection
            elif not user.is_active:
                rejection = OIDCScopeRejected(
                    reason=OIDCRejectionReason.USER_DEACTIVATED,
                    message=f"User {email} is deactivated.",
                )
                self._record_rejection(request, email, external_id, userinfo, rejection)
                raise rejection
            else:
                if user.display_name != name:
                    user.display_name = name
                    user.updated_at = datetime.now(timezone.utc)
                    session.add(user)
                    session.commit()

            self._sync_admin_role(session, user, userinfo, request)
            from backend.core.auth.verified_claims import record_issuer_verified_claims

            record_issuer_verified_claims(
                session,
                user.tenant_id,
                "user",
                str(user.id),
                issuer=str(userinfo.get("iss") or settings.oidc_provider_url),
                subject=str(external_id),
                claims=dict(userinfo),
            )
            session.commit()
            return tokens.issue_token_pair(user)
