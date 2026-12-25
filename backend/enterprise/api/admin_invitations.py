"""Admin endpoints for the pre-approved OIDC invitation list.

Surfaces CRUD over ``pending_user_invitations`` so admins can manage
who's allowed to sign in via OIDC when ``LODGE_OIDC_REQUIRE_INVITATION``
is on. A tenant administrator (``tenant.user.manage``) manages exactly their
own tenant's invitations; a system admin sees every tenant's and may choose
the tenant an invitation belongs to. The actual consumption (linking a sign-in to an invitation row,
flipping ``consumed_at``) happens server-side inside
:func:`backend.enterprise.auth.oidc.OIDCAuthProvider.handle_callback`; this
module never authenticates users -- it just curates the admit list.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel
from sqlalchemy import func, or_
from sqlmodel import Session, col, select

from backend.api.auth.tenant_capabilities import (
    require_administrator,
    require_tenant_capability,
)
from backend.api.deps import get_session
from backend.config import settings
from backend.core.auth.base import AuthUser
from backend.core.auth.system_admin import is_system_admin_request
from backend.core.middleware.tenant_context import get_tenant_id
from backend.core.ops.audit_log import record_event
from backend.enterprise.entitlements import require_enterprise_admin_entitlement
from backend.enterprise.plan_entitlements import require_plan_feature
from backend.models.access.invitations import (
    PendingUserInvitation,
    PendingUserInvitationCreate,
    PendingUserInvitationRead,
)
from backend.modules.billing.plan_limits import limit_refusal
from backend.modules.tenants.limits import (
    TenantLimitExceededError,
    ensure_tenant_user_capacity,
    serialize_user_capacity_checks,
)

# Enterprise-plan gate: every route in this router 403s on a
# Business deployment (see backend.enterprise.entitlements).
router = APIRouter(
    prefix="/admin/invitations",
    tags=["admin", "invitations"],
    dependencies=[
        Depends(require_enterprise_admin_entitlement),
        Depends(require_plan_feature("sso")),
    ],
)


_CANNOT_INVITE = "This address cannot be invited."


def _caller_tenant(user: AuthUser) -> uuid.UUID | None:
    """The tenant a caller administers, or None for a system admin.

    The ambient tenant is the only source: it is never read from a request body.
    A caller with neither a tenant nor system-admin standing is refused, so a
    NULL-tenant principal cannot reach deployment-level invitations by holding
    the capability alone.
    """
    tenant_id = get_tenant_id()
    if tenant_id is None and not is_system_admin_request(user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="System admin privileges required",
        )
    return tenant_id


def _tenant_filter(tenant_id: uuid.UUID | None):
    column = PendingUserInvitation.tenant_id
    return column.is_(None) if tenant_id is None else column == tenant_id  # type: ignore[union-attr]


def _require_tenant_owns_domain(session: Session, tenant_id: uuid.UUID, email: str) -> None:
    """A tenant may only pre-approve addresses on a domain it has verified.

    A tenant invitation is honored by that tenant's own IdP, which the tenant's
    administrator configures. Without proof of domain ownership a tenant could
    invite ``someone@othercompany.com``, have its IdP assert that address, and
    provision (squat) an account for a person it does not employ: the real
    owner's organisation could then no longer provision them, and a later
    deployment-level sign-in could link to the squatted account. Domain
    verification is that proof, so it is required whether or not the tenant's
    SSO config sets ``require_verified_domain``.
    """
    from backend.enterprise.tenants.oidc_domain_verification import get_verified_domains

    domain = email.rsplit("@", 1)[1]
    if domain not in get_verified_domains(session, tenant_id=tenant_id):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Verify that your organisation owns '{domain}' (Authentication, "
                "domain verification) before inviting addresses on it."
            ),
        )


def _invitation_reads(
    session: Session, rows, caller_tenant: uuid.UUID | None
) -> list[PendingUserInvitationRead]:
    """Serialize invitations for the caller.

    A tenant viewer does not learn deployment operators' identities: the
    inviter's email is withheld when the inviter is not a member of the
    viewer's tenant (an operator acting on the tenant's behalf).
    """
    from backend.models.access.users import User

    reads = [PendingUserInvitationRead.model_validate(r) for r in rows]
    if caller_tenant is None:
        return reads
    inviter_ids = {r.invited_by_user_id for r in rows if r.invited_by_user_id}
    members = (
        set(
            session.exec(
                select(User.id).where(
                    col(User.id).in_(inviter_ids),
                    User.tenant_id == caller_tenant,
                )
            ).all()
        )
        if inviter_ids
        else set()
    )
    for read, row in zip(reads, rows):
        if row.invited_by_user_id not in members:
            read.invited_by_email = None
    return reads


def _require_domain_allowed(session: Session, tenant_id: uuid.UUID | None, email: str) -> None:
    """Refuse an address the sign-in gate would refuse, mirroring its precedence:
    the tenant's own allowlist when it sets one, else the deployment allowlist."""
    domain = email.rsplit("@", 1)[1]
    allowed: set[str] | None = None
    if tenant_id is not None:
        from backend.enterprise.tenants.oidc_domain_verification import (
            get_verified_domains,
            tenant_allowed_domains,
        )
        from backend.enterprise.tenants.oidc_service import get_config

        allowed = tenant_allowed_domains(
            get_config(session, tenant_id=tenant_id),
            get_verified_domains(session, tenant_id=tenant_id),
        )
    if allowed is None and settings.oidc_allowed_email_domains:
        allowed = {d.strip().lower() for d in settings.oidc_allowed_email_domains if d.strip()}
    if allowed is not None and domain not in allowed:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Email domain '{domain}' is not allowed to sign in. "
                "Add it to the SSO allowed domains first."
            ),
        )


class InvitationListResponse(BaseModel):
    invitations: list[PendingUserInvitationRead]


def count_active_invitations(session) -> int:
    stmt = (
        select(func.count())
        .select_from(PendingUserInvitation)
        .where(
            PendingUserInvitation.consumed_at.is_(None)  # type: ignore[union-attr]
        )
    )
    return int(session.execute(stmt).scalar() or 0)


@router.get("", response_model=InvitationListResponse)
def list_invitations(
    include_consumed: bool = False,
    _admin: AuthUser = Depends(require_tenant_capability("tenant.user.manage")),
) -> InvitationListResponse:
    """Return invitations, newest first.

    By default only unconsumed rows are returned (the actionable list).
    Pass ``include_consumed=true`` to also see history rows for audit. A tenant
    caller sees only their own tenant's rows; a system admin sees every tenant's.
    """
    caller_tenant = _caller_tenant(_admin)
    with get_session() as session:
        stmt = select(PendingUserInvitation).order_by(
            PendingUserInvitation.created_at.desc()  # type: ignore[attr-defined]
        )
        if caller_tenant is not None:
            stmt = stmt.where(PendingUserInvitation.tenant_id == caller_tenant)
        if not include_consumed:
            stmt = stmt.where(PendingUserInvitation.consumed_at.is_(None))  # type: ignore[union-attr]
        rows = session.exec(stmt).all()
        return InvitationListResponse(invitations=_invitation_reads(session, rows, caller_tenant))


def _ensure_invitation_seat(session: Session, tenant_id: uuid.UUID | None) -> None:
    """Refuse an invitation the organization has no user seat left for.

    Each pending, unexpired invitation holds a seat, so a plan at its user
    limit cannot hand out invitations that would all be refused at sign-in.
    Acceptance checks the limit again (``backend.enterprise.auth.oidc``).
    """
    if tenant_id is None:
        return
    # Lock before counting pending invitations: the user-capacity check takes
    # the same transaction lock, but a pending count read before it could be
    # stale by the time this caller holds it.
    serialize_user_capacity_checks(session)
    now = datetime.now(timezone.utc)
    pending = int(
        session.exec(
            select(func.count())
            .select_from(PendingUserInvitation)
            .where(
                PendingUserInvitation.tenant_id == tenant_id,
                col(PendingUserInvitation.consumed_at).is_(None),
                or_(
                    col(PendingUserInvitation.expires_at).is_(None),
                    col(PendingUserInvitation.expires_at) > now,
                ),
            )
        ).one()
    )
    try:
        ensure_tenant_user_capacity(session, tenant_id, held=pending)
    except TenantLimitExceededError as exc:
        raise limit_refusal(session, tenant_id, exc) from exc


@router.post(
    "",
    response_model=PendingUserInvitationRead,
    status_code=status.HTTP_201_CREATED,
)
def create_invitation(
    body: PendingUserInvitationCreate,
    request: Request,
    _admin: AuthUser = Depends(require_tenant_capability("tenant.user.manage")),
) -> PendingUserInvitationRead:
    """Pre-approve an email for OIDC sign-in.

    Email is lowercased on insert so the unique (tenant, email) index handles
    duplicate-prevention regardless of how the IdP cases the address.

    A tenant caller invites into their own tenant only; the tenant is never
    taken from the body (a body value naming another tenant is refused). A system
    admin may name the tenant, or omit it for a deployment-level invitation.
    Granting admin on first login needs the reserved administrator capability,
    because the invitee becomes an administrator by signing in.
    """
    caller_tenant = _caller_tenant(_admin)
    if caller_tenant is not None:
        if body.tenant_id is not None and body.tenant_id != caller_tenant:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Invitations can only be created for your own tenant",
            )
        target_tenant: uuid.UUID | None = caller_tenant
    else:
        target_tenant = body.tenant_id

    if body.is_admin_on_first_login:
        require_administrator(_admin, action="invite an administrator")

    email = (body.email or "").strip().lower()
    if not email or "@" not in email:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="email must be a non-empty address",
        )

    with get_session() as session:
        if target_tenant is not None and caller_tenant is None:
            from backend.models.tenants.tenants import Tenant

            if session.get(Tenant, target_tenant) is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND, detail="Tenant not found"
                )

        _require_domain_allowed(session, target_tenant, email)
        if caller_tenant is not None:
            _require_tenant_owns_domain(session, caller_tenant, email)

        # An existing user with this email already obviates the need for an
        # invitation. A tenant caller is only told about accounts in their own
        # tenant: answering for other tenants would make this an oracle for
        # whether an address has an account anywhere in the deployment. An
        # invitation for someone whose account lives elsewhere is harmless; that
        # sign-in is refused as a cross-tenant identity conflict.
        from backend.models.access.users import User

        user_lookup = select(User).where(func.lower(User.email) == email)
        if caller_tenant is not None:
            user_lookup = user_lookup.where(User.tenant_id == caller_tenant)
        already_user = session.exec(user_lookup).first()
        if already_user is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    _CANNOT_INVITE
                    if caller_tenant is not None
                    else f"User {email} already exists; no invitation needed."
                ),
            )

        existing = session.exec(
            select(PendingUserInvitation).where(
                # email column is normalized lowercase on insert; direct
                # equality lets the unique index do the lookup.
                PendingUserInvitation.email == email,
                _tenant_filter(target_tenant),
            )
        ).first()
        if existing is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"An unconsumed invitation for {email} already exists."
                    if existing.consumed_at is None
                    else f"{email} was already invited and signed in; delete that record "
                    "to invite again."
                ),
            )

        _ensure_invitation_seat(session, target_tenant)

        invitation = PendingUserInvitation(
            email=email,
            tenant_id=target_tenant,
            is_admin_on_first_login=body.is_admin_on_first_login,
            expires_at=body.expires_at,
            invited_by_user_id=uuid.UUID(_admin.user_id),
            invited_by_email=_admin.email,
        )
        session.add(invitation)
        session.commit()
        session.refresh(invitation)

        record_event(
            session=session,
            event_type="admin.invitation.create",
            actor=_admin,
            target_type="invitation",
            target_id=str(invitation.id),
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
            details={
                "email": invitation.email,
                "tenant_id": str(invitation.tenant_id) if invitation.tenant_id else None,
                "is_admin_on_first_login": invitation.is_admin_on_first_login,
                "expires_at": (
                    invitation.expires_at.isoformat() if invitation.expires_at else None
                ),
            },
        )
        return PendingUserInvitationRead.model_validate(invitation)


@router.delete("/{invitation_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_invitation(
    invitation_id: uuid.UUID,
    request: Request,
    _admin: AuthUser = Depends(require_tenant_capability("tenant.user.manage")),
) -> None:
    """Revoke (or remove the audit history of) an invitation.

    A tenant caller reaching another tenant's invitation gets the same 404 as a
    nonexistent id.
    """
    caller_tenant = _caller_tenant(_admin)
    with get_session() as session:
        invitation = session.get(PendingUserInvitation, invitation_id)
        if invitation is None or (
            caller_tenant is not None and invitation.tenant_id != caller_tenant
        ):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Invitation not found"
            )
        snapshot_email = invitation.email
        snapshot_consumed = invitation.consumed_at
        session.delete(invitation)
        session.commit()
        record_event(
            session=session,
            event_type="admin.invitation.delete",
            actor=_admin,
            target_type="invitation",
            target_id=str(invitation_id),
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
            details={
                "email": snapshot_email,
                "was_consumed": snapshot_consumed is not None,
            },
        )
