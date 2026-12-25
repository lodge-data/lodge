"""A self-serve organization's administrator deletes the organization and everything in it.

Only a self-serve organization can delete itself: one on Free, Starter or
Growth that a self-serve signup or a Microsoft Marketplace purchase created.
An organization on a contract (``plan`` ``enterprise``, or one an operator
set up) is deleted by Lodge on request.

``request_deletion`` does everything that has to happen at once, in the
request's transaction:

* ends billing (``billing.closure``): Stripe subscriptions are canceled with
  no proration, and a Microsoft-billed organization must have canceled in
  Azure first;
* freezes the usage a Stripe-billed organization owes up to now as finalized
  invoices, which the purge charges once this commits;
* ends a running Growth trial as ``organization_deleted``. Its record keeps
  the email, so signing up again with it starts on Free, not a new trial;
* revokes every way in: member accounts are deactivated (every request
  re-reads that), and sessions, API keys, service accounts, OAuth grants,
  share links, embed tokens, published apps and their viewer sessions are
  revoked;
* soft-deletes the tenant, records ``tenant.organization_deleted`` in the
  audit log, which the purge keeps, and sets ``purge_requested_at``.

The scheduled ``organization_purge_1m`` task then charges the frozen usage
and removes the files, tables and rows (``organization_purge``). It runs in
the scheduler's system scope, which a request does not have, and its
duration grows with the stored files.

A member account belongs to exactly one organization (``users.tenant_id``,
and a tenant role can be granted only to that organization's own members),
so the purge deletes every member account and leaves other organizations'
people untouched.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, or_, update
from sqlmodel import Session, col, select

from backend.core.auth.base import AuthUser
from backend.core.ops.audit_log import record_event
from backend.models.access.api_keys import ApiKey
from backend.models.access.guests import Guest
from backend.models.access.oauth import OAuthGrant
from backend.models.access.self_serve_signups import SelfServeSignup
from backend.models.access.service_accounts import ServiceAccount
from backend.models.access.sessions import AuthSession
from backend.models.access.users import User
from backend.models.assets.embed_tokens import AssetEmbedToken
from backend.models.assets.share_links import AssetShareLink
from backend.models.connectors.machine_intake import MachineIntakeSource
from backend.models.modeling.runners import ModelComputeRunner
from backend.models.tenants.growth_trials import GrowthTrial
from backend.models.tenants.share_agreements import TenantShareAgreement
from backend.models.tenants.tenants import Tenant
from backend.models.workspaces.app_publications import PublicAppPublication
from backend.models.workspaces.public_app_access import ExternalApp
from backend.models.workspaces.public_app_viewer_sessions import PublicAppViewerSession
from backend.modules.billing.closure import end_billing_for_deletion, freeze_final_usage
from backend.modules.billing.plan_limits import is_self_serve
from backend.modules.guests.admin import suspend_guest

ORGANIZATION_DELETED = "tenant.organization_deleted"
CONTRACT_ORGANIZATION = (
    "This organization's plan is set by its contract. Contact Lodge to delete it."
)
WRONG_NAME = "Type the organization's name exactly as it is shown to confirm."


class OrganizationDeletionRefused(Exception):
    """The organization cannot be deleted by this request; ``str(exc)`` says why."""


class ConfirmationMismatch(OrganizationDeletionRefused):
    """The typed confirmation is not the organization's exact name."""


@dataclass(frozen=True)
class DeletionCheck:
    """What the danger zone shows before an administrator deletes the organization."""

    name: str
    #: None when the organization can delete itself; otherwise the reason it cannot.
    refusal: str | None
    member_count: int


def confirmation_name(tenant: Tenant) -> str:
    """The name the administrator types to confirm: the one Lodge shows them."""
    return tenant.display_name or tenant.name


def is_self_serve_organization(session: Session, tenant: Tenant) -> bool:
    """On a self-serve plan, and created by a self-serve signup or a marketplace purchase."""
    if not is_self_serve(tenant):
        return False
    if tenant.marketplace is not None:
        return True
    signup = session.exec(
        select(SelfServeSignup.id).where(
            SelfServeSignup.tenant_id == tenant.id, SelfServeSignup.status == "provisioned"
        )
    ).first()
    return signup is not None


def deletion_check(session: Session, tenant: Tenant) -> DeletionCheck:
    members = session.exec(
        select(func.count()).select_from(User).where(col(User.tenant_id) == tenant.id)
    ).one()
    return DeletionCheck(
        name=confirmation_name(tenant),
        refusal=None if is_self_serve_organization(session, tenant) else CONTRACT_ORGANIZATION,
        member_count=members,
    )


def _end_growth_trial(session: Session, tenant_id: uuid.UUID, now: datetime) -> bool:
    trial = session.exec(
        select(GrowthTrial).where(
            GrowthTrial.tenant_id == tenant_id, col(GrowthTrial.ended_at).is_(None)
        )
    ).first()
    if trial is None:
        return False
    trial.ended_at = now
    trial.outcome = "organization_deleted"
    session.add(trial)
    return True


def _suspend_guests(session: Session, tenant_id: uuid.UUID, actor_id: uuid.UUID) -> int:
    """Suspend every guest through the reviewed service, which ends their sessions.

    Guest rows are signed per row by the guest-state guard, so they cannot be
    updated in bulk. A suspended guest cannot sign in by link or password.
    """
    guests = session.exec(
        select(Guest).where(col(Guest.tenant_id) == tenant_id, col(Guest.status) != "suspended")
    ).all()
    for guest in guests:
        suspend_guest(session, guest, by=actor_id, reason="Organization deleted")
    return len(guests)


def _revoke_access(
    session: Session, tenant_id: uuid.UUID, actor_id: uuid.UUID, now: datetime
) -> dict[str, int]:
    """Close every way into the organization; returns how many of each were revoked.

    Members, guests, keys, apps and links all stop working now, not when the
    scheduled purge removes their rows.
    """
    counts = {"guests": _suspend_guests(session, tenant_id, actor_id)}
    members = select(User.id).where(col(User.tenant_id) == tenant_id)
    statements: dict[str, Any] = {
        "members": update(User)
        .where(col(User.tenant_id) == tenant_id, col(User.is_active).is_(True))
        .values(is_active=False),
        "sessions": update(AuthSession)
        .where(col(AuthSession.user_id).in_(members), col(AuthSession.revoked_at).is_(None))
        .values(revoked_at=now),
        "api_keys": update(ApiKey)
        .where(col(ApiKey.tenant_id) == tenant_id, col(ApiKey.revoked_at).is_(None))
        .values(revoked_at=now),
        "service_accounts": update(ServiceAccount)
        .where(
            col(ServiceAccount.tenant_id) == tenant_id,
            col(ServiceAccount.deactivated_at).is_(None),
        )
        .values(deactivated_at=now),
        "oauth_grants": update(OAuthGrant)
        .where(col(OAuthGrant.tenant_id) == tenant_id, col(OAuthGrant.revoked_at).is_(None))
        .values(revoked_at=now, revoked_reason="organization_deleted"),
        "share_links": update(AssetShareLink)
        .where(col(AssetShareLink.tenant_id) == tenant_id, col(AssetShareLink.revoked_at).is_(None))
        .values(revoked_at=now),
        "embed_tokens": update(AssetEmbedToken)
        .where(
            col(AssetEmbedToken.tenant_id) == tenant_id,
            col(AssetEmbedToken.revoked_at).is_(None),
        )
        .values(revoked_at=now),
        "published_apps": update(PublicAppPublication)
        .where(
            col(PublicAppPublication.tenant_id) == tenant_id,
            col(PublicAppPublication.revoked_at).is_(None),
        )
        .values(revoked_at=now, revoked_by=actor_id),
        "app_viewer_sessions": update(PublicAppViewerSession)
        .where(
            col(PublicAppViewerSession.tenant_id) == tenant_id,
            col(PublicAppViewerSession.revoked_at).is_(None),
        )
        .values(revoked_at=now),
        "external_apps": update(ExternalApp)
        .where(col(ExternalApp.tenant_id) == tenant_id, col(ExternalApp.revoked_at).is_(None))
        .values(revoked_at=now, revoked_by=actor_id),
        "compute_runners": update(ModelComputeRunner)
        .where(
            col(ModelComputeRunner.tenant_id) == tenant_id,
            col(ModelComputeRunner.enabled).is_(True),
        )
        .values(enabled=False, disabled_at=now),
        # A machine telemetry token has no revoked state: its stored hash is
        # replaced with one no token hashes to, which ends HTTP and MQTT intake.
        "machine_intake_tokens": update(MachineIntakeSource)
        .where(col(MachineIntakeSource.tenant_id) == tenant_id)
        .values(token_hash=func.encode(func.public.gen_random_bytes(32), "hex")),
        # Shares in both directions: this organization's assets shared out, and
        # other organizations' assets shared in.
        "share_agreements": update(TenantShareAgreement)
        .where(
            or_(
                col(TenantShareAgreement.tenant_owner_id) == tenant_id,
                col(TenantShareAgreement.tenant_recipient_id) == tenant_id,
            ),
            col(TenantShareAgreement.revoked_at).is_(None),
        )
        .values(revoked_at=now, revoked_by_user_id=actor_id),
    }
    for name, statement in statements.items():
        result = session.execute(statement.execution_options(synchronize_session=False))
        counts[name] = int(result.rowcount or 0)  # type: ignore[attr-defined]
    return counts


def request_deletion(
    session: Session, tenant_id: uuid.UUID, *, actor: AuthUser, confirmation: str
) -> list[str]:
    """Delete ``actor``'s organization: end billing, freeze its final usage,
    revoke access, soft-delete, audit.

    Returns the ids of the audit events it wrote, the deletion's last; the
    caller commits and then delivers them.
    Raises ``OrganizationDeletionRefused`` for a contract organization or a
    confirmation that is not the organization's exact name, and the
    ``billing.closure`` errors when billing cannot be ended.
    """
    tenant = session.exec(select(Tenant).where(Tenant.id == tenant_id).with_for_update()).first()
    if tenant is None or tenant.status == "deleted":
        raise LookupError("Organization not found")
    name = confirmation_name(tenant)
    if confirmation != name:
        raise ConfirmationMismatch(WRONG_NAME)
    if not is_self_serve_organization(session, tenant):
        raise OrganizationDeletionRefused(CONTRACT_ORGANIZATION)
    billing = end_billing_for_deletion(session, tenant)
    now = datetime.now(timezone.utc)
    # Frozen here, charged by the purge once this commits.
    final_usage = freeze_final_usage(session, tenant, now=now)
    trial_ended = _end_growth_trial(session, tenant.id, now)
    revoked = _revoke_access(session, tenant.id, uuid.UUID(actor.user_id), now)
    tenant.status = "deleted"
    tenant.deleted_at = now
    tenant.purge_requested_at = now
    session.add(tenant)
    session.flush()
    event_id = record_event(
        session=session,
        event_type=ORGANIZATION_DELETED,
        actor=actor,
        target_type="tenant",
        target_id=str(tenant.id),
        required=True,
        defer_commit=True,
        details={
            "tenant_name": tenant.name,
            "tenant_slug": tenant.slug,
            "plan": tenant.plan,
            "billing": billing,
            "final_usage": final_usage.outcome,
            "growth_trial_ended": trial_ended,
            "revoked": revoked,
        },
    )
    assert event_id is not None
    return [*final_usage.audit_event_ids, event_id]


__all__ = [
    "CONTRACT_ORGANIZATION",
    "ConfirmationMismatch",
    "DeletionCheck",
    "ORGANIZATION_DELETED",
    "OrganizationDeletionRefused",
    "WRONG_NAME",
    "deletion_check",
    "is_self_serve_organization",
    "confirmation_name",
    "request_deletion",
]
