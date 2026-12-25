"""Microsoft Marketplace subscriptions: the organization a purchase configures, and its state.

A buyer subscribes in Microsoft Marketplace and lands on Lodge's landing page
with a token. ``configure_organization`` takes the subscription that token
resolves to and the person who signed in with Microsoft, and creates the
organization: the plan they bought held to its allowances, that person as its
administrator (signing in with Microsoft), and a first project. Lodge then
activates the subscription, which is when Microsoft starts billing.

Afterwards Microsoft reports every change (``operations``), and the daily
reconciliation (``daily``) re-reads each subscription, so a missed webhook
never leaves a stale plan or state. Every mutation here runs in the caller's
transaction; nothing commits.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import func, text
from sqlmodel import Session, select

from backend.core.auth.microsoft.accounts import AUTH_PROVIDER
from backend.core.auth.microsoft.entra_tokens import MicrosoftIdentity
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ops.audit_log import record_event
from backend.models.access.users import User
from backend.models.tenants.tenants import MICROSOFT_MARKETPLACE, Tenant
from backend.models.usage.billing import MarketplaceSubscription
from backend.modules.analytics import events as analytics_events
from backend.modules.billing.marketplace.client import Subscription
from backend.modules.billing.plans import put_preset_in_force
from backend.modules.billing.state import set_billing_state
from backend.modules.metering.presets import PAID_PLAN_PRESETS, held_to_allowance
from backend.modules.tenants.organization import (
    seed_first_admin_and_project,
    tenant_slug,
    unique_tenant_name,
)
from backend.modules.tenants.service import create_tenant

logger = logging.getLogger(__name__)

MICROSOFT = MICROSOFT_MARKETPLACE

#: Microsoft's ``saasSubscriptionStatus`` values, as Lodge stores them.
STATUSES = {
    "PendingFulfillmentStart": "pending",
    "Subscribed": "subscribed",
    "Suspended": "suspended",
    "Unsubscribed": "unsubscribed",
}


class MarketplaceRefused(ValueError):
    """The landing page cannot configure an organization for this purchase.

    ``code`` is the stable reason the landing page turns into its own text.
    """

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def lodge_status(microsoft_status: str) -> str:
    status = STATUSES.get(microsoft_status)
    if status is None:
        raise MarketplaceRefused(
            "unknown_status", f"Unknown subscription status {microsoft_status}"
        )
    return status


def subscription_row(session: Session, external_id: str) -> MarketplaceSubscription | None:
    """The mirrored subscription, locked for this transaction."""
    return session.exec(
        select(MarketplaceSubscription)
        .where(
            MarketplaceSubscription.marketplace == MICROSOFT,
            MarketplaceSubscription.external_id == external_id,
        )
        .with_for_update()
    ).first()


def tenant_subscription(session: Session, tenant_id: uuid.UUID) -> MarketplaceSubscription | None:
    return session.exec(
        select(MarketplaceSubscription).where(MarketplaceSubscription.tenant_id == tenant_id)
    ).first()


def _copy_parties(row: MarketplaceSubscription, subscription: Subscription) -> None:
    row.purchaser_tenant_id = subscription.purchaser.tenant_id
    row.purchaser_object_id = subscription.purchaser.object_id
    row.purchaser_email = subscription.purchaser.email
    row.beneficiary_tenant_id = subscription.beneficiary.tenant_id
    row.beneficiary_object_id = subscription.beneficiary.object_id
    row.beneficiary_email = subscription.beneficiary.email


def record_subscription(session: Session, subscription: Subscription) -> MarketplaceSubscription:
    """Insert or refresh the mirror of ``subscription``; returns the locked row.

    Two landing-page tabs for one purchase race on the unique key, so the
    insert is serialized with an advisory lock on the subscription id.
    """
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:key))"),
        {"key": f"marketplace:{MICROSOFT}:{subscription.id}"},
    )
    row = subscription_row(session, subscription.id)
    if row is None:
        row = MarketplaceSubscription(
            marketplace=MICROSOFT,
            external_id=subscription.id,
            plan_id=subscription.plan_id,
            status=lodge_status(subscription.status),
        )
    row.offer_id = subscription.offer_id
    row.is_test = subscription.is_test
    _copy_parties(row, subscription)
    row.updated_at = datetime.now(timezone.utc)
    session.add(row)
    session.flush()
    return row


def apply_held_plan(session: Session, tenant: Tenant, plan: str) -> None:
    """Put ``plan``'s preset in force with every allowance held to its limit.

    Microsoft bills the flat plan fee and Lodge invoices nothing, so the
    organization has no spend cap and no Stripe customer.
    """
    preset = PAID_PLAN_PRESETS.get(plan)
    if preset is None:
        raise MarketplaceRefused("unknown_plan", f"{plan} is not a Lodge plan")
    tenant.marketplace = MICROSOFT
    tenant.spend_cap_usd = None
    put_preset_in_force(session, tenant, plan, held_to_allowance(preset))


def _locked_tenant(session: Session, row: MarketplaceSubscription) -> Tenant:
    return session.exec(select(Tenant).where(Tenant.id == row.tenant_id).with_for_update()).one()


def change_plan(session: Session, row: MarketplaceSubscription, plan: str | None) -> bool:
    """Move the subscription and its organization to ``plan``; False for a plan Lodge lacks.

    Both the webhook and the daily reconciliation change plans through here,
    so each change is audited and reported to plan analytics once.
    """
    if plan is None or plan not in PAID_PLAN_PRESETS:
        logger.error("Microsoft subscription %s asks for unknown plan %s", row.external_id, plan)
        return False
    previous = row.plan_id
    row.plan_id = plan
    row.updated_at = datetime.now(timezone.utc)
    session.add(row)
    if row.tenant_id is None or previous == plan:
        return True
    tenant = _locked_tenant(session, row)
    apply_held_plan(session, tenant, plan)
    with tenant_scope(tenant.id):
        record_event(
            session=session,
            event_type="tenant.marketplace.plan_changed",
            actor_email=None,
            target_type="tenant",
            target_id=str(tenant.id),
            required=True,
            defer_commit=True,
            details={"marketplace": MICROSOFT, "from": previous, "to": plan},
        )
    analytics_events.plan_changed(
        tenant_id=tenant.id,
        plan=plan,
        billing_interval="",
        previous_plan=previous,
        previous_billing_interval=None,
        session=session,
    )
    return True


def mirror_status(
    session: Session,
    row: MarketplaceSubscription,
    status: str,
    *,
    reason: str,
    now: datetime | None = None,
) -> None:
    """Record Microsoft's state and put its effect on the organization in force.

    Suspended (Microsoft could not charge the buyer) makes the organization
    read-only with its data kept. Unsubscribed cancels it, which starts the
    retention period after which its data is deleted. Subscribed again lifts
    either.
    """
    now = now or datetime.now(timezone.utc)
    row.status = status
    row.updated_at = now
    session.add(row)
    if row.tenant_id is None:
        return
    tenant = _locked_tenant(session, row)
    if status == "subscribed":
        tenant.canceled_at = None
        set_billing_state(session, tenant, "active", reason=reason, now=now)
    elif status == "suspended":
        set_billing_state(session, tenant, "restricted", reason=reason, now=now)
    elif status == "unsubscribed":
        if tenant.canceled_at is None:
            tenant.canceled_at = now
        if tenant.billing_state != "canceled":
            analytics_events.plan_ended(tenant_id=tenant.id, plan=tenant.plan, session=session)
        set_billing_state(session, tenant, "canceled", reason=reason, now=now)
    session.add(tenant)


def _require_party(subscription: Subscription, identity: MicrosoftIdentity) -> None:
    """Refuse anyone who is neither the subscription's beneficiary nor its purchaser."""
    for party in (subscription.beneficiary, subscription.purchaser):
        if party.subject is not None and party.subject == identity.subject:
            return
    raise MarketplaceRefused(
        "not_purchaser", "The signed-in account neither bought nor uses this subscription."
    )


def _signed_in_member(
    session: Session, row: MarketplaceSubscription, identity: MicrosoftIdentity
) -> User:
    user = session.exec(
        select(User).where(
            User.auth_provider == AUTH_PROVIDER,
            User.external_id == identity.subject,
            User.tenant_id == row.tenant_id,
        )
    ).first()
    if user is None:
        raise MarketplaceRefused(
            "already_configured", "This subscription's organization was set up by someone else."
        )
    return user


def _new_admin_email(session: Session, identity: MicrosoftIdentity) -> str:
    """The new administrator's email: one Microsoft vouches for, and no Lodge account has.

    The subscription's own purchaser email comes from the buyer's directory
    and is not vouched for, so it is never used: it would let a buyer claim
    an address they do not own.
    """
    email = identity.verified_email
    if email is None:
        raise MarketplaceRefused(
            "email_unverified", "Microsoft did not vouch for this account's email."
        )
    taken = session.exec(
        select(User.id).where(
            (func.lower(User.email) == email.lower())
            | ((User.auth_provider == AUTH_PROVIDER) & (User.external_id == identity.subject))
        )
    ).first()
    if taken is not None:
        raise MarketplaceRefused(
            "account_exists", "A Lodge account already uses this email or Microsoft account."
        )
    return email.lower()


@dataclass(frozen=True)
class Configured:
    """The account signing in for a purchase, and the first project when the organization is new."""

    user: User
    row: MarketplaceSubscription
    first_project_id: uuid.UUID | None

    @property
    def created(self) -> bool:
        return self.first_project_id is not None


def configure_organization(
    session: Session, subscription: Subscription, identity: MicrosoftIdentity
) -> Configured:
    """The administrator who signs in for this purchase, creating the organization the first time.

    Idempotent per subscription: once an organization exists, the same
    person signing in again returns their account, and anyone else is
    refused. The returning person is checked for membership only: the
    caller holds them to every Sign in with Microsoft refusal. A new
    organization's administrator is the signed-in purchaser or beneficiary,
    linked to their Microsoft account, so they sign in with Microsoft from
    then on. Does not commit.
    """
    status = lodge_status(subscription.status)
    if status == "unsubscribed":
        raise MarketplaceRefused("unsubscribed", "This subscription was canceled.")
    _require_party(subscription, identity)
    row = record_subscription(session, subscription)
    if row.tenant_id is not None:
        return Configured(_signed_in_member(session, row, identity), row, None)
    # Checked before anything is created, so a refused purchase leaves no organization.
    if subscription.plan_id not in PAID_PLAN_PRESETS:
        raise MarketplaceRefused("unknown_plan", f"{subscription.plan_id} is not a Lodge plan")
    email = _new_admin_email(session, identity)
    # The subscription's name is what the buyer called it in Azure.
    name = subscription.name or identity.display_name
    tenant = create_tenant(
        session,
        name=unique_tenant_name(session, name, suffix_id=row.id),
        slug=tenant_slug(name, fallback=email.split("@")[1].split(".")[0], suffix_id=row.id),
        display_name=name,
        settings={"description": f"Organization for {name}, bought through Microsoft Marketplace."},
    )
    apply_held_plan(session, tenant, subscription.plan_id)
    now = datetime.now(timezone.utc)
    user = User(
        email=email,
        display_name=identity.display_name,
        is_active=True,
        auth_provider=AUTH_PROVIDER,
        external_id=identity.subject,
        hashed_password=None,
        force_password_change=False,
        email_verified_at=now,
        tenant_id=tenant.id,
    )
    project = seed_first_admin_and_project(session, tenant, user)
    row.tenant_id = tenant.id
    row.plan_id = subscription.plan_id
    row.status = status
    row.updated_at = now
    session.add(row)
    session.flush()
    with tenant_scope(tenant.id):
        record_event(
            session=session,
            event_type="tenant.marketplace.configured",
            actor_email=email,
            target_type="tenant",
            target_id=str(tenant.id),
            required=True,
            defer_commit=True,
            details={
                "marketplace": MICROSOFT,
                "subscription_id": subscription.id,
                "plan": subscription.plan_id,
                "is_test": subscription.is_test,
            },
        )
    logger.info(
        "Microsoft subscription %s configured tenant %s on %s",
        subscription.id,
        tenant.id,
        subscription.plan_id,
    )
    return Configured(user, row, project.id)


def mark_activated(session: Session, row: MarketplaceSubscription) -> None:
    """Record that Microsoft accepted the activation, so the buyer is now billed."""
    now = datetime.now(timezone.utc)
    row.activated_at = now
    row.status = "subscribed"
    row.updated_at = now
    session.add(row)


__all__ = [
    "MICROSOFT",
    "Configured",
    "MarketplaceRefused",
    "apply_held_plan",
    "change_plan",
    "configure_organization",
    "lodge_status",
    "mark_activated",
    "mirror_status",
    "subscription_row",
    "tenant_subscription",
]
