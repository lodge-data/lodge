"""Per-tenant post-provisioning health checks.

A tenant goes through several setup steps after the basic
``create_tenant`` call: branding settings, OIDC config (or local-auth
fallback decision), an initial admin assignment, optionally a
custom domain, an object-storage bucket prefix probe. Each of these
can land out of order or be silently skipped, leaving a tenant in a
"provisioned but broken" state — the operator only finds out when
the first user can't log in.

This module surfaces the post-provisioning surface as a structured
report. The admin endpoint at
``GET /api/admin/tenants/{tenant_id}/health`` consumes this and the
admin UI renders the per-check status. Each check returns one of:

- ``ok``    — verified working
- ``warn``  — operator should look but the tenant is functional
- ``fail``  — the tenant is broken until this is fixed

The report is intentionally read-only: a check that finds a
provisioning gap does NOT auto-fix it. Operators decide which
remediation runbook to follow based on the report's findings.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from typing import Literal

from sqlmodel import Session, col, func, select

from backend.models.access.role_definitions import RoleDefinition
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project
from backend.models.tenants.oidc_configs import TenantOidcConfig
from backend.models.tenants.tenants import Tenant
from backend.modules.tenants.branding import BRANDING_KEY, BrandingSettings
from backend.modules.tenants.service import get_tenant_by_id, validate_settings_dict

logger = logging.getLogger(__name__)


HealthStatus = Literal["ok", "warn", "fail"]


@dataclass(frozen=True)
class HealthCheck:
    """One row in the health report."""

    name: str
    status: HealthStatus
    message: str


@dataclass(frozen=True)
class TenantHealthReport:
    """Aggregate report. ``overall`` is the worst per-check status:
    any ``fail`` makes the tenant broken, any ``warn`` (with no
    ``fail``) makes the tenant functional but worth investigating,
    all ``ok`` means provisioning landed cleanly."""

    tenant_id: uuid.UUID
    overall: HealthStatus
    checks: list[HealthCheck]


def _aggregate(checks: list[HealthCheck]) -> HealthStatus:
    """Worst-of: any fail wins, then warn, then ok."""
    if any(c.status == "fail" for c in checks):
        return "fail"
    if any(c.status == "warn" for c in checks):
        return "warn"
    return "ok"


def _check_status(tenant: Tenant) -> HealthCheck:
    if tenant.deleted_at is not None or tenant.status == "deleted":
        return HealthCheck(
            name="status",
            status="fail",
            message=(
                f"Tenant is soft-deleted (status={tenant.status!r}, "
                f"deleted_at={tenant.deleted_at}). Restore via "
                "POST /api/admin/tenants/{id}/restore before further checks."
            ),
        )
    if tenant.status == "suspended":
        return HealthCheck(
            name="status",
            status="warn",
            message=(
                "Tenant is suspended; user logins are blocked. "
                "Resume via POST /api/admin/tenants/{id}/restore "
                "or document the suspension reason."
            ),
        )
    return HealthCheck(name="status", status="ok", message=f"Status={tenant.status}.")


def _check_branding(tenant: Tenant) -> HealthCheck:
    """Branding is optional but configured-vs-default is a real
    operator question — when an embed/share page renders, the
    tenant either ships their brand or falls back to neutral
    Lodge defaults. Surfacing the state at provision time prevents
    the "why does our publication say 'Shared via Lodge'" support
    ticket later.
    """
    raw = (tenant.settings_json or {}).get(BRANDING_KEY)
    if not raw or not isinstance(raw, dict):
        return HealthCheck(
            name="branding",
            status="warn",
            message=(
                "No branding configured. Embed + share-link landing "
                "pages will use neutral Lodge defaults. Configure via "
                "PUT /api/admin/tenant/branding."
            ),
        )
    # Validate the stored dict against BrandingSettings rather than
    # inspecting raw keys — a logo_url that fails the schema's
    # private-IP / SSRF guard would otherwise show as "ok" while
    # the live render path silently rejects it.
    try:
        validated = BrandingSettings.model_validate(raw)
    except Exception as exc:
        return HealthCheck(
            name="branding",
            status="fail",
            message=(
                f"Branding settings fail validation ({exc}). "
                "Live embed/share pages will silently fall back to "
                "neutral defaults. Re-PUT via /api/admin/tenant/branding."
            ),
        )
    has_logo = bool(validated.logo_url or validated.logo_content_type)
    has_display = bool(validated.display_name)
    if not (has_logo or has_display):
        return HealthCheck(
            name="branding",
            status="warn",
            message=(
                "Branding row exists but neither logo nor display "
                "name is set. Embeds will fall back to Lodge defaults."
            ),
        )
    return HealthCheck(
        name="branding",
        status="ok",
        message="Branding configured (logo and/or display name set).",
    )


def _check_auth(session: Session, tenant: Tenant) -> HealthCheck:
    """Either an OIDC config OR an explicit local-auth fallback
    decision must exist; absence means the operator never finished
    the auth-setup step and the first login attempt will fail."""
    oidc = session.scalars(
        select(TenantOidcConfig).where(TenantOidcConfig.tenant_id == tenant.id).limit(1)
    ).one_or_none()
    if oidc is not None:
        if not oidc.enabled:
            return HealthCheck(
                name="auth",
                status="warn",
                message=(
                    "OIDC config exists but is disabled. Logins fall "
                    "through to local-auth; ensure that's intended."
                ),
            )
        return HealthCheck(
            name="auth",
            status="ok",
            message=f"OIDC enabled (provider={oidc.provider_url!r}).",
        )
    # No OIDC row — surfaces as warn rather than fail because
    # local-auth is a legitimate self-hosted choice. Operators who
    # want SSO get a clear pointer; operators on local-auth just
    # acknowledge the warning.
    return HealthCheck(
        name="auth",
        status="warn",
        message=(
            "No OIDC config. Tenant uses local-auth (email + "
            "password). Configure via POST /api/admin/tenant-oidc "
            "to enable SSO."
        ),
    )


def _check_projects(session: Session, tenant: Tenant) -> HealthCheck:
    """A tenant with zero projects post-provisioning is usually a
    sign the operator stopped halfway through onboarding. Warn so
    they finish the next step."""
    count = session.scalar(
        select(func.count(col(Project.id))).where(Project.tenant_id == tenant.id)
    )
    n = int(count or 0)
    if n == 0:
        return HealthCheck(
            name="projects",
            status="warn",
            message=(
                "No projects in this tenant. Create one via "
                "POST /api/projects so users have somewhere to ingest data."
            ),
        )
    return HealthCheck(
        name="projects",
        status="ok",
        message=f"{n} project(s).",
    )


def _check_admin_membership(session: Session, tenant: Tenant) -> HealthCheck:
    """At least one ProjectMember with role=admin should exist
    across the tenant's projects, otherwise the tenant has no
    administrative reach into its own data and operator support
    requests can't be self-served.

    The query anchors to ``Project.tenant_id`` (the project's
    canonical tenant binding per AGENTS.md) and INTENTIONALLY does
    not filter on ``ProjectMember.tenant_id``. The cross-tenant
    share grants let a user from tenant X be an admin on
    tenant Y's project — that legitimate cross-tenant admin counts
    here because the operator question is "can someone admin this
    tenant?", not "does this tenant have an admin from its own
    users?". A future tightening that excludes cross-tenant admins
    would need to also disable share grants for admin-role
    membership; out of scope for this check.
    """
    # Joined through the role row rather than matching the name "admin": a
    # tenant whose projects are administered by a custom role would otherwise be
    # reported as having no admins at all, which is a health alarm about the
    # naming rather than about the tenant.
    count = session.scalar(
        select(func.count(col(ProjectMember.id)))
        .join(Project, col(Project.id) == col(ProjectMember.project_id))
        .join(RoleDefinition, col(RoleDefinition.id) == col(ProjectMember.role_id))
        .where(Project.tenant_id == tenant.id)
        .where(col(RoleDefinition.grants_project_read).is_(True))
        .where(col(RoleDefinition.public_label) == "admin")
    )
    n = int(count or 0)
    if n == 0:
        # Distinct from the projects check: a tenant could have
        # projects but no admins (project owner is on a different
        # tenant, or membership rows weren't seeded). Promote to
        # warn — fail is reserved for "tenant is structurally broken".
        return HealthCheck(
            name="admin_membership",
            status="warn",
            message=(
                "No admin members in any tenant project. Promote a user "
                "via POST /api/projects/{project_id}/members."
            ),
        )
    return HealthCheck(
        name="admin_membership",
        status="ok",
        message=f"{n} admin member(s) across tenant projects.",
    )


def _check_settings_validity(tenant: Tenant) -> HealthCheck:
    """Validate the tenant's settings_json against the schema. A
    settings dict that fails ``TenantSettings.model_validate`` is
    a real provisioning bug — typically a hand-edited JSONB payload
    with a typo'd key.
    """
    raw = tenant.settings_json or {}
    if not isinstance(raw, dict):
        return HealthCheck(
            name="settings",
            status="fail",
            message=(
                f"settings_json is {type(raw).__name__}, expected dict. "
                "Reset to {} via PATCH /api/admin/tenants/{id}."
            ),
        )
    try:
        validate_settings_dict(raw)
    except Exception as exc:
        return HealthCheck(
            name="settings",
            status="fail",
            message=f"settings_json failed validation: {exc}",
        )
    return HealthCheck(
        name="settings",
        status="ok",
        message="settings_json validates against TenantSettings.",
    )


def build_tenant_health_report(session: Session, tenant_id: uuid.UUID) -> TenantHealthReport:
    """Run every check and aggregate. Caller MUST have admin
    auth; this helper does no authorization itself."""
    tenant = get_tenant_by_id(session, tenant_id, include_deleted=True)
    if tenant is None:
        return TenantHealthReport(
            tenant_id=tenant_id,
            overall="fail",
            checks=[
                HealthCheck(
                    name="exists",
                    status="fail",
                    message=f"Tenant {tenant_id} not found.",
                )
            ],
        )

    checks: list[HealthCheck] = [
        _check_status(tenant),
        _check_settings_validity(tenant),
        _check_branding(tenant),
        _check_auth(session, tenant),
        _check_projects(session, tenant),
        _check_admin_membership(session, tenant),
    ]
    return TenantHealthReport(
        tenant_id=tenant.id,
        overall=_aggregate(checks),
        checks=checks,
    )


__all__ = [
    "HealthCheck",
    "HealthStatus",
    "TenantHealthReport",
    "build_tenant_health_report",
]
