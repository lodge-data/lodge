"""Operator acceptance: a verified signup becomes a managed organization.

An operator accepts a verified request that is waiting for one. The
organization is provisioned on the Standard catalogue preset under an
Enterprise contract that Lodge invoices by hand, so it has no Stripe customer
or subscription. A failed or abandoned attempt is cleaned up completely, and
the request keeps its verification so it can be accepted again. A starting
use case chosen at signup is queued exactly as for a Free signup.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

from sqlmodel import Session, select

from backend.core.auth.password_setup import (
    build_password_setup_path,
    issue_password_setup_token,
)
from backend.models.access.password_tokens import PasswordSetupToken
from backend.models.access.self_serve_signups import SelfServeSignup
from backend.models.access.users import User
from backend.models.tenants.tenants import Tenant
from backend.modules.tenants.organization_purge import purge_organization
from backend.modules.tenants.self_serve import (
    SelfServeSignupError,
    SelfServeUnavailableError,
    assert_provisioning_ready,
    first_login_path,
)
from backend.modules.tenants.self_serve_provision import (
    provision_organization,
    report_workspace_provisioned,
)
from backend.modules.tenants.self_serve_use_cases import queue_starting_use_case

logger = logging.getLogger(__name__)

ACCEPTABLE_STATUSES = frozenset({"verified", "accepted"})
_PROVISIONING_STALE_AFTER = timedelta(hours=1)


def _password_setup_path(
    plaintext: str, project_id: uuid.UUID, *, starting_use_case: str | None
) -> str:
    next_path = quote(first_login_path(project_id, starting_use_case=starting_use_case), safe="")
    return f"{build_password_setup_path(plaintext)}&next={next_path}"


def _status_before_provisioning(signup: SelfServeSignup) -> str:
    """The furthest step this signup reached before provisioning began."""
    if signup.accepted_at is not None:
        return "accepted"
    if signup.verified_at is not None:
        return "verified"
    return "pending"


def _cleanup_failed_provision(
    session: Session,
    *,
    signup_id: uuid.UUID,
) -> None:
    """Remove durable partial work while preserving the verification request."""

    session.rollback()
    signup = session.get(SelfServeSignup, signup_id)
    tenant_id = signup.tenant_id if signup is not None else None
    if signup is not None:
        signup.status = _status_before_provisioning(signup)
        signup.tenant_id = None
        signup.user_id = None
        signup.project_id = None
        session.add(signup)
        session.flush()
    if tenant_id is None:
        session.commit()
        return
    tenant = session.get(Tenant, tenant_id)
    if tenant is None:
        session.commit()
        return
    now = datetime.now(timezone.utc)
    tenant.status = "deleted"
    tenant.deleted_at = now
    # The purge commits this with its claim; if it then fails,
    # organization_purge_1m finishes the partial tenant.
    tenant.purge_requested_at = now
    session.add(tenant)
    session.flush()
    try:
        purge_organization(session, tenant_id)
    except Exception:  # noqa: BLE001
        logger.exception("failed to remove partial tenant=%s", tenant_id)
        raise


def accept_and_provision(
    session: Session,
    *,
    signup_id: uuid.UUID,
    accepted_by_user_id: uuid.UUID,
    accepted_by_email: str,
) -> tuple[SelfServeSignup, User, str, PasswordSetupToken]:
    """Accept one verified request as a managed organization."""

    assert_provisioning_ready()
    row = session.exec(
        select(SelfServeSignup).where(SelfServeSignup.id == signup_id).with_for_update()
    ).first()
    if row is None:
        raise SelfServeSignupError("Signup request not found.")
    now = datetime.now(timezone.utc)
    if row.status == "provisioning":
        updated_at = row.updated_at
        if updated_at.tzinfo is None:
            updated_at = updated_at.replace(tzinfo=timezone.utc)
        if now - updated_at < _PROVISIONING_STALE_AFTER:
            raise SelfServeSignupError("This organization is already being created.")
        _cleanup_failed_provision(session, signup_id=signup_id)
        row = session.exec(
            select(SelfServeSignup).where(SelfServeSignup.id == signup_id).with_for_update()
        ).first()
        if row is None:
            raise SelfServeUnavailableError("The previous signup could not be recovered.")
    if row.status not in ACCEPTABLE_STATUSES:
        raise SelfServeSignupError("Only a verified signup request can be accepted.")
    # A managed organization's plan is its contract, not a
    # self-serve plan the visitor picked on the pricing page.
    row.plan = None
    row.billing_interval = None
    if row.status != "accepted":
        row.accepted_at = now
        row.accepted_by_user_id = accepted_by_user_id
        row.accepted_by_email = accepted_by_email
    # Acceptance evidence and the provisioning claim land in one commit while
    # the row lock is held. Concurrent accept requests therefore cannot both
    # allocate a tenant for the same verified request.
    row.status = "provisioning"
    session.add(row)
    session.commit()
    try:
        tenant, user, project = provision_organization(session, row, managed=True)
        plaintext, setup_token = issue_password_setup_token(
            session,
            user=user,
            created_by_user_id=accepted_by_user_id,
        )
        # The use case the visitor chose is copied in by the same sweep as a
        # Free signup's, once this commit lands.
        queue_starting_use_case(session, row)
        report_workspace_provisioned(session, row, tenant=tenant, user=user, project=project)
        session.commit()
        session.refresh(row)
        session.refresh(user)
        session.refresh(setup_token)
    except Exception:
        _cleanup_failed_provision(
            session,
            signup_id=signup_id,
        )
        raise
    return (
        row,
        user,
        _password_setup_path(plaintext, project.id, starting_use_case=row.starting_use_case),
        setup_token,
    )


__all__ = ["ACCEPTABLE_STATUSES", "accept_and_provision"]
