"""Create a self-serve organization: its tenant, first admin, first project, plan and first chat.

``provision_organization`` builds the tenant, the admin and the first project
for any signup row. ``provision_free_organization`` is the self-serve path:
it also puts the Free plan in force (``billing.free_plan.start_free_plan``,
through ``self_serve_credits`` so a refused AI credit is retried later),
starts the Growth trial when the person chose Growth on the pricing page
(``self_serve_plan_entry``), turns the idea given at signup into the first
chat, queues the chosen starting use case and reports the new organization
to analytics. Email
signups reach it from the verification page (``complete_email_signup``), and
Google and Microsoft sign-ins from their callback (``self_serve_identity``).
Nothing here commits, except ``complete_email_signup``, so a failure anywhere
leaves no organization behind.
"""

from __future__ import annotations

import logging
import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlmodel import Session, select

from backend.core.auth.external_accounts import user_with_email
from backend.core.auth.local import hash_password
from backend.core.auth.password_setup import validate_new_password
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.self_serve_signups import SelfServeSignup
from backend.models.access.users import User
from backend.models.communications.conversations import Conversation, Message
from backend.models.projects.projects import Project
from backend.models.tenants.tenants import Tenant
from backend.modules.analytics import events as analytics_events
from backend.modules.metering.policy import AIFundingPolicy
from backend.modules.tenants.organization import (
    seed_first_admin_and_project,
    tenant_slug,
    unique_tenant_name,
)
from backend.modules.tenants.self_serve import (
    SelfServeSignupError,
    assert_self_serve_ready,
    first_login_path,
    hash_verification_token,
    organization_name,
)
from backend.modules.tenants.self_serve_credits import start_signup_free_plan
from backend.modules.tenants.self_serve_plan_entry import (
    STARTER,
    row_plan_choice,
    start_chosen_trial,
)
from backend.modules.tenants.service import create_tenant

logger = logging.getLogger(__name__)

_NAME_MAX_LENGTH = 256
#: bcrypt reads at most this many bytes of a password and refuses longer ones.
_PASSWORD_MAX_BYTES = 72


#: AI a managed organization can use before an operator sets its contract.
MANAGED_STARTING_AI = AIFundingPolicy(included_monthly_usd=25, after_allowance="pause")


@dataclass(frozen=True)
class ProvisionedOrganization:
    signup_id: uuid.UUID
    tenant: Tenant
    user: User
    project: Project
    #: Where the new admin lands: the first chat, the copied use case, or the app gallery.
    landing_path: str
    #: ``month`` or ``year`` when the person chose Starter: once signed in,
    #: they go to Starter's Checkout before landing. None otherwise.
    starter_interval: str | None = None


def _initial_settings(row: SelfServeSignup, *, managed: bool) -> dict[str, object]:
    """The new tenant's settings before any plan applies.

    A managed organization follows the deployment's default resource limits and
    starts on a small AI allowance; an operator then sets what its contract
    says. A Free organization starts
    with only its description; ``start_free_plan`` then puts the Free plan in
    force.
    """
    if not managed:
        return {"description": f"Self-serve organization for {row.company}."}
    return {
        "ai_funding": MANAGED_STARTING_AI.model_dump(mode="json"),
        "description": f"Managed organization for {row.company}.",
    }


def provision_organization(
    session: Session,
    row: SelfServeSignup,
    *,
    managed: bool,
    hashed_password: str | None = None,
    auth_provider: str = "local",
    external_id: str | None = None,
) -> tuple[Tenant, User, Project]:
    """Create the tenant, its first admin and the first project for ``row``. Does not commit.

    The admin signs in with ``hashed_password`` (an email signup), with the
    linked ``auth_provider``/``external_id`` (Google or Microsoft), or, for a
    managed organization, with the password-setup link the operator sends.
    """
    if not row.company.strip():
        row.company = organization_name(row.display_name or row.email.split("@")[0])
    tenant = create_tenant(
        session,
        name=unique_tenant_name(session, row.company, suffix_id=row.id),
        slug=tenant_slug(row.company, fallback=row.email_domain.split(".")[0], suffix_id=row.id),
        display_name=row.company,
        settings=_initial_settings(row, managed=managed),
    )
    # Recorded before anything else is seeded: when seeding commits part of
    # the work and then fails, the managed cleanup finds the tenant to purge
    # through this column.
    row.tenant_id = tenant.id
    user = User(
        email=row.email,
        display_name=row.display_name,
        is_active=True,
        auth_provider=auth_provider,
        external_id=external_id,
        hashed_password=hashed_password,
        force_password_change=False,
        email_verified_at=datetime.now(timezone.utc),
        tenant_id=tenant.id,
    )
    project = seed_first_admin_and_project(session, tenant, user)
    row.user_id = user.id
    row.project_id = project.id
    row.status = "provisioned"
    session.add(row)
    return tenant, user, project


def _first_chat(
    session: Session, row: SelfServeSignup, user: User, project: Project
) -> Conversation:
    """The idea given at signup as the first chat's opening message. Flushes.

    Signup runs with no signed-in caller, and row-level security admits a
    chat only for a person who can read its project, so the rows are written
    as the new admin, in the new organization.
    """
    with tenant_scope(project.tenant_id), principal_scope(AccessPrincipal("user", str(user.id))):
        conversation = Conversation(
            tenant_id=project.tenant_id,
            user_id=user.id,
            project_id=project.id,
            title="First project",
        )
        session.add(conversation)
        session.flush()
        session.add(
            Message(
                tenant_id=project.tenant_id,
                conversation_id=conversation.id,
                role="user",
                content=row.intended_workflow,
                metadata_json={"signup_prompt": True},
            )
        )
        session.flush()
    return conversation


def report_workspace_provisioned(
    session: Session, row: SelfServeSignup, *, tenant: Tenant, user: User, project: Project
) -> None:
    """Queue the provisioning event for after the caller commits.

    The deferred send already swallows its own failures; this guard covers the
    queueing itself, because analytics must never fail provisioning.
    """
    try:
        analytics_events.workspace_provisioned(
            signup_id=row.id,
            anonymous_id=row.posthog_distinct_id,
            tenant_id=tenant.id,
            user_id=user.id,
            project_id=project.id,
            plan=tenant.plan,
            starting_use_case=row.starting_use_case,
            session=session,
        )
    except Exception:  # noqa: BLE001
        logger.exception("Provisioning analytics for signup %s could not be queued", row.id)


def provision_free_organization(
    session: Session,
    row: SelfServeSignup,
    *,
    hashed_password: str | None = None,
    auth_provider: str = "local",
    external_id: str | None = None,
) -> ProvisionedOrganization:
    """Create ``row``'s organization on the Free plan, ready to use. Does not commit."""
    from backend.modules.tenants.self_serve_use_cases import queue_starting_use_case

    choice = row_plan_choice(row)
    row.plan, row.billing_interval = choice.plan, choice.interval
    tenant, user, project = provision_organization(
        session,
        row,
        managed=False,
        hashed_password=hashed_password,
        auth_provider=auth_provider,
        external_id=external_id,
    )
    # Write the signup row while it is still outside any tenant: putting the
    # plan in force works inside the new tenant, where row-level security
    # would no longer match the row's earlier state.
    session.flush()
    start_signup_free_plan(session, row, tenant)
    session.flush()
    start_chosen_trial(session, row, tenant)
    session.flush()
    conversation = _first_chat(session, row, user, project) if row.intended_workflow else None
    queue_starting_use_case(session, row)
    session.flush()
    report_workspace_provisioned(session, row, tenant=tenant, user=user, project=project)
    landing = first_login_path(
        project.id,
        starting_use_case=row.starting_use_case,
        conversation_id=conversation.id if conversation is not None else None,
    )
    return ProvisionedOrganization(
        signup_id=row.id,
        tenant=tenant,
        user=user,
        project=project,
        landing_path=landing,
        starter_interval=choice.interval if choice.plan == STARTER else None,
    )


def _locked_pending(session: Session, token: str) -> SelfServeSignup:
    row = session.exec(
        select(SelfServeSignup)
        .where(SelfServeSignup.token_hash == hash_verification_token(token))
        .with_for_update()
    ).first()
    if row is None:
        raise SelfServeSignupError("This verification link is invalid.")
    expires_at = row.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if expires_at < datetime.now(timezone.utc):
        raise SelfServeSignupError("This verification link has expired. Sign up again.")
    if row.status != "pending":
        raise SelfServeSignupError("This verification link has already been used.")
    return row


def complete_email_signup(
    session: Session, *, token: str, password: str, display_name: str | None
) -> ProvisionedOrganization:
    """Consume a verification link: set the password and create the Free organization.

    The name is required when the request did not carry one. Commits once,
    after everything exists, so a refusal or failure leaves the link usable.
    """
    assert_self_serve_ready(session)
    row = _locked_pending(session, token)
    name = (display_name or "").strip() or row.display_name.strip()
    if not name:
        raise SelfServeSignupError("Enter your name.")
    if len(name) > _NAME_MAX_LENGTH:
        raise SelfServeSignupError(f"Use a name of at most {_NAME_MAX_LENGTH} characters.")
    try:
        validate_new_password(password)
    except ValueError as exc:
        raise SelfServeSignupError(str(exc)) from exc
    if len(password.encode()) > _PASSWORD_MAX_BYTES:
        raise SelfServeSignupError(f"Use a password of at most {_PASSWORD_MAX_BYTES} characters.")
    if user_with_email(session, row.email) is not None:
        # Someone signed up with Google or Microsoft using this email after
        # the request was sent. That account is theirs to sign in to.
        raise SelfServeSignupError("This email already has a Lodge account. Sign in instead.")
    now = datetime.now(timezone.utc)
    if row.display_name.strip() != name:
        row.display_name = name
        row.company = organization_name(name)
    row.verified_at = now
    row.token_hash = hash_verification_token(secrets.token_urlsafe(32))
    row.expires_at = now
    analytics_events.signup_email_verified(
        signup_id=row.id, anonymous_id=row.posthog_distinct_id, session=session
    )
    provisioned = provision_free_organization(session, row, hashed_password=hash_password(password))
    session.commit()
    session.refresh(provisioned.user)
    logger.info("Email signup %s created Free organization %s", row.id, provisioned.tenant.id)
    return provisioned


__all__ = [
    "ProvisionedOrganization",
    "complete_email_signup",
    "provision_free_organization",
    "provision_organization",
    "report_workspace_provisioned",
]
