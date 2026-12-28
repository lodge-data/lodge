"""Self-serve hosted app subdomains (``<slug>.<base>``, e.g. ``basketball.lodge.ac``).

A publisher may assign a lowercase RFC-1123 slug to a live publication when
``LODGE_PUBLIC_APP_SUBDOMAIN_BASE`` is configured. The wildcard DNS record on
that base routes every ``<slug>.<base>`` to nginx, ``verified_hostnames``
includes every live slug so the TLS reconciler provisions and withdraws certs
automatically, and ``GET /api/branding`` resolves the host to a ``/`` landing
for the publication across all access modes.
"""

from __future__ import annotations

import re
import uuid
from typing import Optional

from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select

from backend.config import settings
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.tenants.custom_domain_landings import TenantDomainLanding
from backend.models.tenants.custom_domains import TenantCustomDomain
from backend.models.tenants.tenants import Tenant
from backend.models.workspaces.app import AppWorkspace
from backend.models.workspaces.app_publications import PublicAppPublication
from backend.models.workspaces.public_app_access import PublicAppAccessPolicy
from backend.modules.public_apps.availability import binding_is_live
from backend.modules.public_apps.service import (
    PublicAppUnavailable,
    check_release,
    live_publication,
)

_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,61}[a-z0-9]$")

#: Subdomain labels reserved for platform, edge routing, email, and infrastructure.
RESERVED_SUBDOMAIN_SLUGS: frozenset[str] = frozenset(
    {
        "account",
        "accounts",
        "admin",
        "alpha",
        "api",
        "app",
        "apps",
        "assets",
        "auth",
        "beta",
        "billing",
        "blog",
        "cdn",
        "console",
        "dashboard",
        "dev",
        "dns",
        "docs",
        "files",
        "ftp",
        "grafana",
        "health",
        "healthz",
        "help",
        "ide",
        "imap",
        "internal",
        "joinlodge",
        "legal",
        "lodge",
        "lodgelabs",
        "login",
        "mail",
        "mcp",
        "media",
        "metrics",
        "ns1",
        "ns2",
        "oauth",
        "oidc",
        "pop",
        "portal",
        "preview",
        "privacy",
        "prod",
        "realtime",
        "root",
        "saml",
        "security",
        "smtp",
        "sso",
        "staging",
        "static",
        "status",
        "studio",
        "support",
        "system",
        "terms",
        "test",
        "trust",
        "webhook",
        "webhooks",
        "ws",
        "www",
    }
)


class InvalidSubdomainError(ValueError):
    """Raised when a subdomain slug is malformed, reserved, or subdomains are disabled."""


class SubdomainCollisionError(ValueError):
    """Raised when the requested subdomain is already claimed by another app or domain."""


def public_app_subdomain_base() -> str | None:
    """Normalized base domain for self-serve app subdomains, or ``None`` if disabled."""
    raw = (settings.public_app_subdomain_base or "").strip().lower().rstrip(".")
    return raw or None


def validate_subdomain_slug(raw: str) -> str:
    """Normalize and validate one subdomain label, or raise :class:`InvalidSubdomainError`."""
    if not isinstance(raw, str):
        raise InvalidSubdomainError("Subdomain must be a string")
    slug = raw.strip().lower()
    if not slug:
        raise InvalidSubdomainError("Subdomain must not be empty")
    if not _SLUG_RE.fullmatch(slug):
        raise InvalidSubdomainError(
            "Subdomain must be 2–63 lowercase letters, digits, or hyphens "
            "and cannot start or end with a hyphen"
        )
    if slug in RESERVED_SUBDOMAIN_SLUGS:
        raise InvalidSubdomainError(f"{slug!r} is reserved")
    return slug


def subdomain_hostname(slug: str | None) -> str | None:
    """Full hostname ``<slug>.<base>``, or ``None`` when slug or base is unset."""
    base = public_app_subdomain_base()
    if not slug or not base:
        return None
    return f"{slug}.{base}"


def subdomain_url(slug: str | None) -> str | None:
    """Full ``https://<slug>.<base>`` URL, or ``None`` when slug or base is unset."""
    host = subdomain_hostname(slug)
    return f"https://{host}" if host else None


def slug_from_hostname(domain: str | None) -> str | None:
    """Extract the single-label slug if ``domain`` sits directly under the base domain."""
    base = public_app_subdomain_base()
    if not domain or not base:
        return None
    suffix = f".{base}"
    if not domain.endswith(suffix):
        return None
    label = domain[: -len(suffix)]
    if not label or "." in label or not _SLUG_RE.fullmatch(label):
        return None
    return label


def _forget_host_cache() -> None:
    from backend.core.enterprise_hooks import forget_cached_hosts

    forget_cached_hosts()


def _publication_is_active(session: Session, pub: PublicAppPublication) -> bool:
    if pub.revoked_at is not None or not pub.subdomain_slug:
        return False
    if pub.tenant_id is not None:
        tenant = session.get(Tenant, pub.tenant_id)
        if tenant is None or tenant.deleted_at is not None:
            return False
    if not binding_is_live(session, publication_id=pub.id, token_hash=pub.token_hash):
        return False
    access = session.scalar(
        select(PublicAppAccessPolicy).where(
            col(PublicAppAccessPolicy.app_workspace_id) == pub.app_workspace_id
        )
    )
    try:
        check_release(session, project_id=pub.project_id, tenant_id=pub.tenant_id, access=access)
    except PublicAppUnavailable:
        return False
    return True


def resolve_subdomain_publication(
    session: Session, *, domain: str
) -> Optional[PublicAppPublication]:
    """Resolve ``<slug>.<base>`` to its active live publication, or ``None``.

    Must be called with ``tenant_scope(None)`` so cross-tenant RLS does not
    hide the owning publication on an unauthenticated host lookup.
    """
    slug = slug_from_hostname(domain)
    if slug is None:
        return None
    pub = session.scalar(
        select(PublicAppPublication).where(
            col(PublicAppPublication.subdomain_slug) == slug,
            col(PublicAppPublication.revoked_at).is_(None),
        )
    )
    if pub is None or not _publication_is_active(session, pub):
        return None
    return pub


def live_subdomain_hostnames(session: Session) -> list[str]:
    """Every active ``<slug>.<base>`` hostname across the installation, sorted."""
    base = public_app_subdomain_base()
    if base is None:
        return []
    pubs = list(
        session.scalars(
            select(PublicAppPublication).where(
                col(PublicAppPublication.revoked_at).is_(None),
                col(PublicAppPublication.subdomain_slug).is_not(None),
            )
        )
    )
    hosts = [
        f"{pub.subdomain_slug}.{base}"
        for pub in pubs
        if pub.subdomain_slug and _publication_is_active(session, pub)
    ]
    return sorted(set(hosts))


def domain_conflicts_with_live_subdomain(
    session: Session, *, domain: str, tenant_id: uuid.UUID
) -> bool:
    """True when ``domain`` is already claimed as a live app subdomain by another tenant."""
    slug = slug_from_hostname(domain)
    if slug is None:
        return False
    with tenant_scope(None):
        pub = session.scalar(
            select(PublicAppPublication).where(
                col(PublicAppPublication.subdomain_slug) == slug,
                col(PublicAppPublication.revoked_at).is_(None),
            )
        )
    if pub is None:
        return False
    return pub.tenant_id != tenant_id


def check_subdomain_available(
    session: Session,
    *,
    workspace: AppWorkspace,
    slug: str,
    exclude_publication_id: uuid.UUID | None = None,
) -> str:
    """Validate ``slug`` and confirm no other live app or custom domain owns it."""
    base = public_app_subdomain_base()
    if base is None:
        raise InvalidSubdomainError("Hosted app subdomains are not enabled on this deployment")
    cleaned = validate_subdomain_slug(slug)
    hostname = f"{cleaned}.{base}"
    # Global collision check across all tenants (publications + tenant custom domains).
    with tenant_scope(None):
        query = select(PublicAppPublication).where(
            col(PublicAppPublication.subdomain_slug) == cleaned,
            col(PublicAppPublication.revoked_at).is_(None),
        )
        if exclude_publication_id is not None:
            query = query.where(col(PublicAppPublication.id) != exclude_publication_id)
        if session.scalar(query) is not None:
            raise SubdomainCollisionError(f"{hostname} is already taken")
        existing_domain = session.scalar(
            select(TenantCustomDomain).where(col(TenantCustomDomain.domain) == hostname)
        )
        if existing_domain is not None:
            if existing_domain.tenant_id != workspace.tenant_id:
                raise SubdomainCollisionError(f"{hostname} is already in use")
            root_landing = session.scalar(
                select(TenantDomainLanding).where(
                    col(TenantDomainLanding.domain_id) == existing_domain.id,
                    col(TenantDomainLanding.path) == "/",
                )
            )
            if root_landing is not None and root_landing.app_workspace_id != workspace.id:
                raise SubdomainCollisionError(
                    f"{hostname} is already mapped to another page in your organization"
                )
    return cleaned


def set_publication_subdomain(
    session: Session,
    *,
    workspace: AppWorkspace,
    slug: str | None,
) -> PublicAppPublication:
    """Assign or clear the self-serve subdomain slug on a live publication."""
    pub = live_publication(session, workspace.id)
    if pub is None:
        raise LookupError("Publish this app before choosing a subdomain")

    cleaned: str | None = None
    if slug is not None and slug.strip() != "":
        cleaned = check_subdomain_available(
            session, workspace=workspace, slug=slug, exclude_publication_id=pub.id
        )

    pub.subdomain_slug = cleaned
    session.add(pub)
    try:
        session.flush()
    except IntegrityError as exc:
        session.rollback()
        host = subdomain_hostname(cleaned) or cleaned
        raise SubdomainCollisionError(f"{host} is already taken") from exc
    _forget_host_cache()
    return pub


__all__ = [
    "InvalidSubdomainError",
    "RESERVED_SUBDOMAIN_SLUGS",
    "SubdomainCollisionError",
    "check_subdomain_available",
    "domain_conflicts_with_live_subdomain",
    "live_subdomain_hostnames",
    "public_app_subdomain_base",
    "resolve_subdomain_publication",
    "set_publication_subdomain",
    "slug_from_hostname",
    "subdomain_hostname",
    "subdomain_url",
    "validate_subdomain_slug",
]
