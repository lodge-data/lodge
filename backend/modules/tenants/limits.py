"""Capacity-limit helpers for managed deployments.

The enforcement model is intentionally small:

* ``LODGE_DEPLOYMENT_MAX_TENANTS`` caps non-deleted tenant rows.
* ``LODGE_DEFAULT_MAX_USERS`` / ``PROJECTS`` / ``STORAGE_GB`` /
  ``NOTEBOOK_SESSIONS`` provide deployment defaults.
* Per-tenant ``settings_json`` overrides those defaults when a cap is
  set directly on the tenant.

Callers that create capacity-bearing resources use these helpers before
the write. A malformed tenant settings row fails closed for write paths
by reading as zero capacity.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Optional

from sqlalchemy import func, or_, text
from sqlmodel import Session, col, select

from backend.config import settings
from backend.models.access.users import User, member_ids
from backend.models.projects.projects import Project
from backend.models.tenants.tenants import Tenant
from backend.modules.tenants.settings import get_effective_tenant_quota


@dataclass(frozen=True)
class TenantLimitExceededError(Exception):
    """Raised when a write would exceed a configured capacity cap."""

    resource: str
    quota_key: str
    limit: int
    current: int
    requested: int = 1

    def __str__(self) -> str:
        """What the person who was refused reads, so never the raw field names."""
        if self.quota_key.startswith("deployment_"):
            owner, fix = "This Lodge installation", "Whoever runs it can raise the limit."
        else:
            owner, fix = "This organization", "A Lodge administrator can raise the limit."
        noun = "organization" if self.resource == "tenant" else self.resource
        if self.limit != 1:
            noun += "s"
        return (
            f"{owner} is limited to {self.limit} {noun}, and {self.current} "
            f"{'is' if self.current == 1 else 'are'} already in use. {fix}"
        )


@dataclass(frozen=True)
class TenantContextRequiredError(Exception):
    """Raised when a tenant-scoped quota exists but no tenant can be resolved."""

    quota_key: str

    def __str__(self) -> str:
        return (
            "A new project has to belong to an organization, and this account is not "
            "signed in to one. Sign in with an account that belongs to the organization."
        )


def _count(session: Session, stmt) -> int:
    return int(session.exec(stmt).one() or 0)


# Advisory-lock key serializing user-capacity checks. The check is
# count-then-insert, so without a lock N concurrent creates each see
# current=limit-1 and all pass, overshooting the cap. The transaction-
# scoped lock holds until the caller's commit, closing the window.
_USER_CAPACITY_LOCK_KEY = 0x1_0D6E_05E7  # arbitrary constant, unique to this check


def serialize_user_capacity_checks(session: Session) -> None:
    session.execute(
        text("SELECT pg_advisory_xact_lock(:key)"),
        {"key": _USER_CAPACITY_LOCK_KEY},
    )


def serialize_project_capacity_checks(session: Session, tenant_id: uuid.UUID) -> None:
    """Serialize one tenant's project-capacity checks until the caller commits.

    The check is count-then-insert, so two concurrent creates would both see
    ``limit - 1`` projects and both pass. The lock is per tenant, so one
    organization's creates never wait on another's.
    """
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:scope, 0))"),
        {"scope": f"tenant-project-capacity:{tenant_id}"},
    )


def tenant_user_count(session: Session, tenant_id: uuid.UUID) -> int:
    """Active users of one tenant: what ``max_users`` counts."""
    return _count(
        session,
        select(func.count())
        .select_from(User)
        .where(col(User.id).in_(member_ids(tenant_id)), User.is_active == True),  # noqa: E712
    )


def tenant_project_count(
    session: Session, tenant_id: uuid.UUID, *, include_legacy: Optional[bool] = None
) -> int:
    """Projects of one tenant: what ``max_projects`` counts.

    On a single-customer install unscoped (legacy) projects count too.
    """
    if include_legacy is None:
        include_legacy = settings.deployment_max_tenants == 1
    tenant_filter = col(Project.tenant_id) == tenant_id
    if include_legacy:
        tenant_filter = or_(tenant_filter, col(Project.tenant_id).is_(None))
    return _count(session, select(func.count()).select_from(Project).where(tenant_filter))


def resolve_project_create_tenant_id(
    session: Session,
    tenant_id: Optional[uuid.UUID],
) -> Optional[uuid.UUID]:
    """Resolve the tenant that should own a newly-created project.

    Managed single-customer installs (``deployment_max_tenants == 1``)
    have exactly one active tenant, so infer it whenever the caller
    carries no tenant context -- a system admin creating the first
    projects on a fresh customer VPS is the normal case, not an error.

    A self-hosted install's first administrator belongs to no tenant, and
    first-run setup adds their organization beside the seeded default one, so
    the count above never settles it. The one organization anybody uses does:
    a project left outside it cannot run an import.

    Otherwise, legacy deployments can still create unscoped projects
    when no project cap is configured. Once ``max_projects`` exists,
    allowing a NULL tenant silently bypasses quota enforcement, so
    multi-tenant installs must pass X-Tenant-Id or use a tenant-bound
    user token.
    """
    if tenant_id is not None:
        return tenant_id
    inferred = infer_single_active_tenant_id(session)
    if inferred is None:
        inferred = _only_tenant_in_use(session)
    if inferred is not None:
        return inferred
    if settings.default_max_projects is None:
        return None
    raise TenantContextRequiredError(quota_key="max_projects")


def _only_tenant_in_use(session: Session) -> Optional[uuid.UUID]:
    """The one active tenant that owns a project, or None when several do."""
    tenant_ids = session.exec(
        select(Tenant.id)
        .where(
            col(Tenant.deleted_at).is_(None),
            col(Tenant.status) == "active",
            select(Project.id).where(col(Project.tenant_id) == col(Tenant.id)).exists(),
        )
        .limit(2)
    ).all()
    return tenant_ids[0] if len(tenant_ids) == 1 else None


def infer_single_active_tenant_id(session: Session) -> Optional[uuid.UUID]:
    """The one active tenant on a managed single-customer install, else None.

    Only infers on ``deployment_max_tenants == 1`` deployments, and only
    when exactly one active tenant exists -- anything else is ambiguous
    and the caller decides how to handle the absence.
    """
    if settings.deployment_max_tenants != 1:
        return None
    tenant_ids = session.exec(
        select(Tenant.id)
        .where(col(Tenant.deleted_at).is_(None), col(Tenant.status) == "active")
        .limit(2)
    ).all()
    if len(tenant_ids) == 1:
        return tenant_ids[0]
    return None


def ensure_deployment_tenant_capacity(session: Session, *, requested: int = 1) -> None:
    """Raise if creating ``requested`` tenants would exceed the deploy cap."""
    limit = settings.deployment_max_tenants
    if limit is None:
        return
    current = _count(
        session,
        select(func.count()).select_from(Tenant).where(col(Tenant.deleted_at).is_(None)),
    )
    if current + requested > limit:
        raise TenantLimitExceededError(
            resource="tenant",
            quota_key="deployment_max_tenants",
            limit=limit,
            current=current,
            requested=requested,
        )


def ensure_tenant_user_capacity(
    session: Session,
    tenant_id: Optional[uuid.UUID],
    *,
    requested: int = 1,
    held: int = 0,
) -> None:
    """Raise if creating or reactivating users would exceed max_users.

    ``deployment_max_users`` (clamped to the plan ceiling on Business
    installs) is a deployment-wide check: it counts tenantless users
    too and cannot be raised by a per-tenant ``settings_json``
    override. ``held`` seats (pending invitations) count toward both
    caps as if they were users already.
    """
    deployment_limit = settings.deployment_max_users
    if deployment_limit is not None or tenant_id is not None:
        serialize_user_capacity_checks(session)
    if deployment_limit is not None:
        current = held + _count(
            session,
            select(func.count()).select_from(User).where(User.is_active == True),  # noqa: E712
        )
        if current + requested > deployment_limit:
            raise TenantLimitExceededError(
                resource="user",
                quota_key="deployment_max_users",
                limit=deployment_limit,
                current=current,
                requested=requested,
            )
    if tenant_id is None:
        return
    limit = get_effective_tenant_quota(
        session,
        tenant_id,
        "max_users",
        default_on_error=0,
    )
    if limit is None:
        return
    current = tenant_user_count(session, tenant_id) + held
    if current + requested > limit:
        raise TenantLimitExceededError(
            resource="user",
            quota_key="max_users",
            limit=limit,
            current=current,
            requested=requested,
        )


def tenant_seat_usage(
    session: Session, tenant_id: Optional[uuid.UUID]
) -> tuple[int, Optional[int]]:
    """``(seats_used, seats_limit)`` under the cap that binds first.

    Mirrors :func:`ensure_tenant_user_capacity`: the deployment cap counts
    every active user, the tenant cap counts the tenant's. The pair returned
    is the one with the fewest seats left, so ``used >= limit`` means the next
    invite is refused. ``limit`` is ``None`` when neither cap is set.
    """

    def active_users() -> int:
        return _count(
            session,
            select(func.count()).select_from(User).where(User.is_active == True),  # noqa: E712
        )

    tenant_used = tenant_user_count(session, tenant_id) if tenant_id else active_users()
    candidates: list[tuple[int, int]] = []
    tenant_limit = (
        get_effective_tenant_quota(session, tenant_id, "max_users", default_on_error=0)
        if tenant_id is not None
        else None
    )
    if tenant_limit is not None:
        candidates.append((tenant_used, tenant_limit))
    if settings.deployment_max_users is not None:
        deployment_used = tenant_used if tenant_id is None else active_users()
        candidates.append((deployment_used, settings.deployment_max_users))
    if not candidates:
        return tenant_used, None
    return min(candidates, key=lambda pair: pair[1] - pair[0])


def ensure_tenant_project_capacity(
    session: Session,
    tenant_id: Optional[uuid.UUID],
    *,
    requested: int = 1,
    include_legacy: Optional[bool] = None,
) -> None:
    """Raise if creating projects would exceed max_projects.

    Takes the tenant's project-capacity lock first, so the caller's insert
    must commit in the same transaction for the check to hold under
    concurrent creates.
    """
    if tenant_id is None:
        return
    limit = get_effective_tenant_quota(
        session,
        tenant_id,
        "max_projects",
        default_on_error=0,
    )
    if limit is None:
        return
    serialize_project_capacity_checks(session, tenant_id)
    current = tenant_project_count(session, tenant_id, include_legacy=include_legacy)
    if current + requested > limit:
        raise TenantLimitExceededError(
            resource="project",
            quota_key="max_projects",
            limit=limit,
            current=current,
            requested=requested,
        )


__all__ = [
    "TenantContextRequiredError",
    "TenantLimitExceededError",
    "ensure_deployment_tenant_capacity",
    "ensure_tenant_project_capacity",
    "ensure_tenant_user_capacity",
    "infer_single_active_tenant_id",
    "resolve_project_create_tenant_id",
    "serialize_project_capacity_checks",
    "serialize_user_capacity_checks",
    "tenant_project_count",
    "tenant_seat_usage",
    "tenant_user_count",
]
