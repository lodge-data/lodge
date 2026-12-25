"""Shared helpers for admin user management routes."""

from __future__ import annotations

import logging
import uuid

from fastapi import HTTPException, status
from sqlmodel import Session

from backend.api.auth import is_system_admin_request
from backend.core.auth.base import AuthUser
from backend.models.access.password_tokens import PasswordSetupToken
from backend.models.access.users import User
from backend.models.tenants.tenants import Tenant

logger = logging.getLogger(__name__)


def actor_user_id(actor: AuthUser) -> uuid.UUID | None:
    try:
        return uuid.UUID(actor.user_id)
    except (TypeError, ValueError):
        return None


def validate_explicit_tenant_assignment(
    session: Session,
    admin: AuthUser,
    tenant_id: uuid.UUID | None,
) -> None:
    """Guard an admin explicitly binding a user to ``tenant_id``.

    Only a system admin (no tenant binding, no ambient scope) may pick a
    tenant or clear one (``None`` = deployment scope); a tenant-scoped
    admin always operates within their own tenant, and letting them name
    one would allow cross-tenant user moves. A non-``None`` target must
    be a live tenant.
    """
    if not is_system_admin_request(admin):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only a system admin can change a tenant binding",
        )
    if tenant_id is None:
        return
    tenant = session.get(Tenant, tenant_id)
    if tenant is None or tenant.deleted_at is not None or tenant.status != "active":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="tenant_id must reference an active tenant",
        )


_actor_user_id = actor_user_id


def admin_authority_shortfall(
    session: Session,
    actor: AuthUser,
    target: User,
    *,
    changes_admin_status: bool = False,
    held: frozenset[str] | None = None,
    shared: set[uuid.UUID] | None = None,
) -> str | None:
    """Why ``actor`` may not manage ``target``'s account, or ``None`` if they may.

    ``tenant.user.manage`` is grantable without ``users.is_admin``. Without this
    check such a grant could promote an account (one the grantee controls, say)
    to admin, or deactivate and delete colleagues who hold authority the grantee
    does not. It is the role API's rule, that a grant cannot exceed its
    granter's authority, applied to the accounts that carry grants: the
    target's tenant capabilities (direct and through groups) must be ones the
    actor holds. Administrators themselves are unaffected.
    """
    from backend.api.auth.tenant_capabilities import is_administrator

    if not is_system_admin_request(actor) and target.id in (
        shared if shared is not None else shared_accounts([target.id])
    ):
        return "Only deployment administrators can change a shared account"
    if is_administrator(actor):
        return None
    if changes_admin_status:
        return "Only an administrator can change admin status"
    if target.is_admin:
        return "Only an administrator can manage an administrator account"
    from backend.api.auth.tenant_capabilities import caller_tenant_capabilities
    from backend.modules.permissions.tenant_roles import resolve_tenant_capabilities

    target_capabilities = resolve_tenant_capabilities(
        session, tenant_id=target.tenant_id, user_id=target.id
    )
    exceeded = target_capabilities - (
        held if held is not None else caller_tenant_capabilities(actor)
    )
    if exceeded:
        return "This account holds authority you do not: " + ", ".join(sorted(exceeded))
    return None


def require_admin_authority_over(
    session: Session,
    actor: AuthUser,
    target: User,
    *,
    changes_admin_status: bool = False,
) -> None:
    """Raise 403 when :func:`admin_authority_shortfall` names a reason."""
    reason = admin_authority_shortfall(
        session, actor, target, changes_admin_status=changes_admin_status
    )
    if reason is not None:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=reason)


async def deliver_setup_link_email(
    session: Session,
    *,
    user: User,
    setup_token: PasswordSetupToken,
    setup_path: str,
) -> tuple[bool, str | None]:
    """Try to email a freshly issued password-setup link to its user.

    Called AFTER the token row is committed so a provider failure can
    never roll back user creation. On success the token is marked
    email-delivered (consuming it then stamps ``email_verified_at``).
    Returns ``(sent, error)``: ``(False, None)`` means no email delivery
    is configured for this deployment (copy-the-link flow); ``(False,
    "...")`` means a sender is configured but the send failed.
    """
    from starlette.concurrency import run_in_threadpool

    from backend.modules.communications.email_sender import EmailDeliveryError
    from backend.modules.communications.onboarding_email import (
        send_password_setup_email,
    )

    try:
        # The Resend transport is a blocking httpx call with a 10s
        # timeout; run it off the event loop so a slow provider stalls
        # only this request, not every request on the worker.
        sent = await run_in_threadpool(
            lambda: send_password_setup_email(
                session,
                tenant_id=user.tenant_id,
                email=user.email,
                display_name=user.display_name,
                setup_path=setup_path,
                expires_at=setup_token.expires_at,
            )
        )
    except EmailDeliveryError as exc:
        logger.warning(
            "password-setup email to %s failed; falling back to the copy-the-link flow: %s",
            user.email,
            exc,
        )
        return False, str(exc)
    if sent:
        # No commit here: both call sites invoke record_event next,
        # which always commits (it must, to release the audit-chain
        # advisory lock), flushing this stamp with it.
        setup_token.delivered_via_email = True
        session.add(setup_token)
    return sent, None


def shared_accounts(ids: list[uuid.UUID]) -> set[uuid.UUID]:
    """Check global account ownership without exposing other organization identities."""
    from sqlmodel import col, select

    from backend.core.db.session import get_control_session
    from backend.core.middleware.tenant_context import get_tenant_id, tenant_scope
    from backend.models.access.users import TenantMembership

    tenant = get_tenant_id()
    if not ids or tenant is None:
        return set()
    with tenant_scope(None), get_control_session() as control:
        return set(
            control.exec(
                select(TenantMembership.user_id).where(
                    col(TenantMembership.user_id).in_(ids),
                    TenantMembership.tenant_id != tenant,
                    col(TenantMembership.is_active).is_(True),
                )
            ).all()
        )
