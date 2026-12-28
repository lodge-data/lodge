"""SaaS tenant onboarding orchestrator.

A complete tenant goes from zero to passing the post-provisioning
health check through a 5-step bootstrap: tenant row, first admin
user (with
project-admin assignment via an initial project), branding, and
identity-provider config (OIDC or explicit local-auth fallback).

This module wraps those steps as a single ``onboard_tenant`` call
that operators run once per new customer. Each step's failure is
captured in the response with which step failed and why.

The orchestrator commits the tenant row only after the admin and
project steps (when those are requested) succeed — if either of
the core steps fails, the tenant flush is rolled back so the slug
is freed for a clean retry. Branding and OIDC commit independently
and a failure on either does NOT roll the tenant back; the operator
retries those individually.

The response embeds the :class:`TenantHealthReport` so the
operator confirms the tenant landed in ``overall=ok`` (or sees
exactly which checks haven't passed yet).
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field
from sqlmodel import Session, select

from backend.models.access.users import User
from backend.models.tenants.tenants import Tenant
from backend.modules.permissions.members import add_member
from backend.modules.permissions.tenant_roles import sync_tenant_admin_grant
from backend.modules.tenants.branding import BrandingSettings, set_branding
from backend.modules.tenants.health import (
    TenantHealthReport,
    build_tenant_health_report,
)
from backend.modules.tenants.limits import (
    ensure_tenant_project_capacity,
    ensure_tenant_user_capacity,
)
from backend.modules.tenants.service import create_tenant

logger = logging.getLogger(__name__)


StepName = Literal["tenant", "admin_user", "project", "branding", "oidc"]
StepStatus = Literal["ok", "skipped", "failed"]


class DuplicateAdminEmailError(Exception):
    """Raised when ``admin.email`` is already attached to a User row.

    The orchestrator refuses to silently bind a pre-existing user as
    the new tenant's admin because that User may belong to another
    tenant via existing project memberships. Attaching them here
    would be a cross-tenant authorization grant the existing user
    never consented to. Operators that genuinely want to reuse an
    existing user must do so via the manual flow.
    """


@dataclass(frozen=True)
class StepResult:
    name: StepName
    status: StepStatus
    detail: str


class AdminUserSpec(BaseModel):
    email: str
    display_name: str
    password: str = Field(min_length=12, max_length=256)


class ProjectSpec(BaseModel):
    name: str = Field(min_length=1, max_length=512)
    description: Optional[str] = None


class OidcSpec(BaseModel):
    """OIDC config payload. Field names mirror
    :class:`TenantOidcConfigCreate` so the orchestrator can splat
    via ``model_dump(exclude_none=True)``.
    """

    provider_url: str
    client_id: str
    client_secret: str
    provider_name: Optional[str] = None
    # Space-separated string (OIDC's wire format). Defaults live in
    # ``TenantOidcConfigCreate``; omit here to take them.
    scopes: Optional[str] = None
    enabled: bool = True
    # Comma-separated string. Empty = "any domain". Omit to take
    # the model default.
    allowed_email_domains: Optional[str] = None
    auto_create_users: bool = True
    require_invitation: bool = False


class TenantOnboardRequest(BaseModel):
    """One-shot tenant bootstrap payload."""

    name: str = Field(min_length=1, max_length=255)
    slug: str = Field(min_length=1, max_length=63, pattern=r"^[a-z][a-z0-9-]*$")
    display_name: Optional[str] = None
    settings: Optional[dict[str, Any]] = None
    admin: Optional[AdminUserSpec] = None
    project: Optional[ProjectSpec] = None
    branding: Optional[BrandingSettings] = None
    oidc: Optional[OidcSpec] = None


@dataclass(frozen=True)
class OnboardingResult:
    tenant_id: uuid.UUID
    steps: list[StepResult]
    health: TenantHealthReport


def _safe_detail(exc: BaseException) -> str:
    """Return a caller-safe error label.

    Raw ``str(exc)`` from SQLAlchemy / driver layers can include the
    failing SQL plus parameter values (passwords, secrets). We log
    the full exception server-side via ``logger.exception`` and
    return only the exception class name to the caller.
    """
    return type(exc).__name__


def _step_admin_user(
    session: Session, tenant: Tenant, spec: AdminUserSpec
) -> tuple[Optional[User], StepResult]:
    """Create the first admin user.

    Refuses to reuse an existing User with the same email — that
    would silently grant tenant access to a user who may belong to
    another tenant via existing project memberships. Operators
    seeing this rejection should drop into the manual flow.
    """
    from backend.core.auth.local import hash_password

    try:
        existing = session.scalars(select(User).where(User.email == spec.email)).first()
        if existing is not None:
            raise DuplicateAdminEmailError(
                f"A user with email {spec.email!r} already exists. "
                "Refuse to silently bind an existing user as a new tenant's "
                "admin (cross-tenant authorization side-channel). "
                "Use the manual provisioning flow instead."
            )
        ensure_tenant_user_capacity(session, tenant.id)
        user = User(
            email=spec.email,
            display_name=spec.display_name,
            hashed_password=hash_password(spec.password),
            is_admin=True,
            tenant_id=tenant.id,
        )
        session.add(user)
        session.flush()
        # The flush is what gives the row an id the grant can reference. A new
        # tenant's first admin is created here, and 0446 only backfilled tenants
        # that existed when it ran, so without this every tenant onboarded after
        # the migration would have an admin holding no tenant capability.
        sync_tenant_admin_grant(session, user)
        return user, StepResult(
            name="admin_user",
            status="ok",
            detail=f"Created user {user.id}.",
        )
    except DuplicateAdminEmailError as exc:
        # Caller-safe: the email is what the operator submitted, not
        # a leaked DB internal.
        return None, StepResult(name="admin_user", status="failed", detail=str(exc))
    except Exception as exc:
        logger.exception("Onboarding admin_user step failed")
        return None, StepResult(name="admin_user", status="failed", detail=_safe_detail(exc))


def _step_project(
    session: Session,
    *,
    tenant: Tenant,
    owner_user: User,
    spec: ProjectSpec,
) -> StepResult:
    """Create the initial project + admin membership.

    ``tenant_id`` flows from the freshly-created tenant (parent),
    not from any contextvar — preserving the tenant-binding
    invariant.
    """
    from backend.models.projects.projects import Project

    try:
        ensure_tenant_project_capacity(session, tenant.id)
        project = Project(
            id=uuid.uuid4(),
            name=spec.name,
            description=spec.description,
            owner_id=owner_user.id,
            tenant_id=tenant.id,
        )
        session.add(project)
        session.flush()
        add_member(
            session,
            project_id=project.id,
            user_id=owner_user.id,
            role="admin",
            added_by=owner_user.id,
            tenant_id=tenant.id,
        )
        return StepResult(
            name="project",
            status="ok",
            detail=f"Created project {project.id} with admin member.",
        )
    except Exception as exc:
        logger.exception("Onboarding project step failed")
        return StepResult(name="project", status="failed", detail=_safe_detail(exc))


def _step_branding(session: Session, *, tenant: Tenant, spec: BrandingSettings) -> StepResult:
    try:
        set_branding(session, tenant_id=tenant.id, branding=spec)
        session.commit()
        return StepResult(name="branding", status="ok", detail="Branding applied.")
    except Exception as exc:
        logger.exception("Onboarding branding step failed")
        return StepResult(name="branding", status="failed", detail=_safe_detail(exc))


def _step_oidc(session: Session, *, tenant: Tenant, spec: OidcSpec) -> StepResult:
    """Configure the tenant's IdP. Optional — skipping leaves the
    tenant on local-auth (health check warns)."""
    from backend.core.enterprise_hooks import upsert_tenant_oidc_config as upsert_config
    from backend.models.tenants.oidc_configs import TenantOidcConfigCreate

    try:
        body = TenantOidcConfigCreate(**spec.model_dump(exclude_none=True))
        upsert_config(session, tenant_id=tenant.id, body=body)
        return StepResult(
            name="oidc",
            status="ok",
            detail=f"OIDC configured (provider={spec.provider_url}, enabled={spec.enabled}).",
        )
    except Exception as exc:
        logger.exception("Onboarding oidc step failed")
        return StepResult(name="oidc", status="failed", detail=_safe_detail(exc))


def onboard_tenant(
    session: Session,
    request: TenantOnboardRequest,
    *,
    actor_id: Optional[uuid.UUID] = None,
) -> OnboardingResult:
    """Run the full tenant onboarding sequence.

    Step order: tenant -> admin_user -> project -> branding -> oidc.

    The tenant + admin_user + project steps form a single "core"
    transaction: ``create_tenant`` only flushes, so if the admin
    or project step fails before the first commit, ``rollback()``
    removes the tenant flush and frees the slug for retry.
    Branding and OIDC commit independently (they're optional
    add-ons); a failure on either does NOT roll the tenant back.
    """
    steps: list[StepResult] = []

    tenant = create_tenant(
        session,
        name=request.name,
        slug=request.slug,
        display_name=request.display_name,
        settings=request.settings,
        actor_id=actor_id,
    )

    admin_user: Optional[User] = None
    if request.admin is not None:
        admin_user, admin_step = _step_admin_user(session, tenant, request.admin)
        if admin_step.status == "failed":
            session.rollback()
            health = build_tenant_health_report(session, tenant.id)
            steps.append(
                StepResult(
                    name="tenant",
                    status="failed",
                    detail="Rolled back: admin_user step failed before tenant could commit.",
                )
            )
            steps.append(admin_step)
            return OnboardingResult(tenant_id=tenant.id, steps=steps, health=health)
        steps.append(StepResult(name="tenant", status="ok", detail=f"Created tenant {tenant.id}."))
        steps.append(admin_step)
    else:
        session.commit()
        steps.append(StepResult(name="tenant", status="ok", detail=f"Created tenant {tenant.id}."))
        steps.append(
            StepResult(
                name="admin_user",
                status="skipped",
                detail=(
                    "No admin spec provided. Bootstrap via OIDC auto_create_users or invite later."
                ),
            )
        )

    if request.project is not None and admin_user is not None:
        project_step = _step_project(
            session, tenant=tenant, owner_user=admin_user, spec=request.project
        )
        if project_step.status == "failed":
            session.rollback()
            steps.append(project_step)
            health = build_tenant_health_report(session, tenant.id)
            return OnboardingResult(tenant_id=tenant.id, steps=steps, health=health)
        session.commit()
        session.refresh(tenant)
        session.refresh(admin_user)
        steps.append(project_step)
    else:
        if admin_user is not None:
            session.commit()
            session.refresh(tenant)
            session.refresh(admin_user)
        reason = (
            "No project spec provided."
            if request.project is None
            else "Skipped because admin_user step did not produce an owner."
        )
        steps.append(StepResult(name="project", status="skipped", detail=reason))

    if request.branding is not None:
        steps.append(_step_branding(session, tenant=tenant, spec=request.branding))
    else:
        steps.append(
            StepResult(
                name="branding",
                status="skipped",
                detail="No branding spec provided. Embeds will use neutral Lodge defaults.",
            )
        )

    if request.oidc is not None:
        steps.append(_step_oidc(session, tenant=tenant, spec=request.oidc))
    else:
        steps.append(
            StepResult(
                name="oidc",
                status="skipped",
                detail="No OIDC spec provided. Tenant uses local-auth.",
            )
        )

    health = build_tenant_health_report(session, tenant.id)
    return OnboardingResult(tenant_id=tenant.id, steps=steps, health=health)


__all__ = [
    "AdminUserSpec",
    "DuplicateAdminEmailError",
    "OidcSpec",
    "OnboardingResult",
    "ProjectSpec",
    "StepResult",
    "TenantOnboardRequest",
    "onboard_tenant",
]
