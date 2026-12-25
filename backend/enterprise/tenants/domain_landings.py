"""What a verified tenant custom domain opens, per path.

An administrator maps ``/`` (or ``/<slug>``) on a verified domain to the
organization's Apps page, or to one of the tenant's App Workspaces. An app
must be published with ``organization`` access when the landing is saved,
and it is checked again every time the landing is resolved: a revoked
publication, or one switched to another access mode, stops resolving instead
of exposing its link.

Landing paths share the URL space with the Lodge app on that domain, so a
slug may not be the first segment of any Lodge route or server path.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import and_, or_
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select

from backend.models.tenants.custom_domain_landings import (
    LANDING_OPENS_APP,
    LANDING_OPENS_APPS_PAGE,
    TenantDomainLanding,
)
from backend.models.tenants.custom_domains import TenantCustomDomain
from backend.models.workspaces.app import AppWorkspace
from backend.models.workspaces.app_publications import PublicAppPublication
from backend.models.workspaces.public_app_access import PublicAppAccessPolicy
from backend.modules.public_apps.access import ACCESS_ORGANIZATION
from backend.modules.public_apps.availability import binding_is_live
from backend.modules.public_apps.service import publication_link_token

_SLUG = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?$")

#: First path segments that already mean something on a Lodge host: the
#: SPA's top-level routes and the paths nginx serves itself. A test keeps
#: this in step with the router in ``frontend/src/App.tsx``.
RESERVED_SEGMENTS: frozenset[str] = frozenset(
    {
        "a",
        "admin",
        "api",
        "apps",
        "app-network-embed-host",
        "app-preview-host",
        "artifacts",
        "assets",
        "auth",
        "change-password",
        "collabora",
        "confirm-email",
        "connections",
        "docs",
        "embed",
        "grafana",
        "health",
        "healthz",
        "home",
        "ingest",
        "login",
        "marketplace",
        "metrics",
        "oauth",
        "projects",
        "public-apps",
        "realtime-collab",
        "research",
        "search",
        "set-password",
        "settings",
        "setup",
        "share",
        "status",
        "ws",
    }
)


class InvalidLandingError(ValueError):
    """The path or app cannot be used as a landing. Endpoint maps to 422."""


@dataclass(frozen=True)
class OrganizationApp:
    app_workspace_id: uuid.UUID
    name: str
    project_id: uuid.UUID
    project_name: str


@dataclass(frozen=True)
class ResolvedLanding:
    path: str
    #: ``app`` or ``apps_page``.
    opens: str
    #: The app's hosted link; ``None`` for the Apps page.
    link: str | None


def normalize_landing_path(value: str) -> str:
    """``/`` or ``/<slug>`` in canonical form, or :class:`InvalidLandingError`."""
    if not isinstance(value, str):
        raise InvalidLandingError("path must be a string")
    cleaned = value.strip().lower().rstrip("/")
    if cleaned in ("", "/"):
        return "/"
    if not cleaned.startswith("/"):
        cleaned = f"/{cleaned}"
    slug = cleaned[1:]
    if not _SLUG.fullmatch(slug):
        raise InvalidLandingError(
            "a landing path is / or one segment of lowercase letters, digits and hyphens"
        )
    if slug in RESERVED_SEGMENTS:
        raise InvalidLandingError(f"/{slug} is already used by Lodge on every domain")
    return cleaned


def _organization_audience(tenant_id: uuid.UUID) -> Any:
    """An outer-joined access policy that opens the app to the tenant's members.

    No policy row means the hosted default, organization access.
    """
    return or_(
        col(PublicAppAccessPolicy.id).is_(None),
        and_(
            col(PublicAppAccessPolicy.mode) == ACCESS_ORGANIZATION,
            col(PublicAppAccessPolicy.tenant_id) == tenant_id,
        ),
    )


def _organization_link(
    session: Session, *, app_workspace_id: uuid.UUID, tenant_id: uuid.UUID
) -> str | None:
    """The live hosted link of the tenant's app published for its organization.

    Reads only the publication and its access policy, as an anonymous public
    request does: the app workspace itself is read only as an authenticated
    viewer, when the app is opened.
    """
    found = session.execute(
        select(PublicAppPublication)
        .outerjoin(
            PublicAppAccessPolicy,
            col(PublicAppAccessPolicy.app_workspace_id)
            == col(PublicAppPublication.app_workspace_id),
        )
        .where(
            col(PublicAppPublication.app_workspace_id) == app_workspace_id,
            col(PublicAppPublication.tenant_id) == tenant_id,
            col(PublicAppPublication.revoked_at).is_(None),
            _organization_audience(tenant_id),
        )
    ).first()
    if found is None:
        return None
    publication = found[0]
    if not binding_is_live(
        session, publication_id=publication.id, token_hash=publication.token_hash
    ):
        return None
    return publication_link_token(publication)


def _owned_domain(
    session: Session, *, tenant_id: uuid.UUID, domain_id: uuid.UUID
) -> TenantCustomDomain:
    domain = session.get(TenantCustomDomain, domain_id)
    if domain is None or domain.tenant_id != tenant_id:
        raise LookupError("domain not found")
    return domain


def organization_apps(session: Session, *, tenant_id: uuid.UUID) -> list[OrganizationApp]:
    """The tenant's live apps published for its organization, for the landing picker."""
    from backend.models.projects.projects import Project

    rows = session.exec(
        select(AppWorkspace, Project)
        .outerjoin(
            PublicAppAccessPolicy,
            col(PublicAppAccessPolicy.app_workspace_id) == col(AppWorkspace.id),
        )
        .join(
            PublicAppPublication,
            col(PublicAppPublication.app_workspace_id) == col(AppWorkspace.id),
        )
        .join(Project, col(Project.id) == col(AppWorkspace.project_id))
        .where(
            col(AppWorkspace.tenant_id) == tenant_id,
            col(AppWorkspace.archived_at).is_(None),
            _organization_audience(tenant_id),
            col(PublicAppPublication.revoked_at).is_(None),
        )
        .order_by(col(Project.name), col(AppWorkspace.name))
    ).all()
    return [
        OrganizationApp(
            app_workspace_id=workspace.id,
            name=workspace.name,
            project_id=project.id,
            project_name=project.name,
        )
        for workspace, project in rows
    ]


@dataclass(frozen=True)
class LandingState:
    row: TenantDomainLanding
    #: The hosted link the path opens now; ``None`` for the Apps page, and once
    #: the app is revoked or no longer published for its organization.
    link: str | None

    @property
    def live(self) -> bool:
        """Whether visiting the path opens something right now."""
        return self.row.opens == LANDING_OPENS_APPS_PAGE or self.link is not None


def _landing_states(session: Session, *, domain_id: uuid.UUID) -> list[LandingState]:
    rows = session.exec(
        select(TenantDomainLanding)
        .where(col(TenantDomainLanding.domain_id) == domain_id)
        .order_by(col(TenantDomainLanding.path))
    )
    return [
        LandingState(
            row=row,
            link=(
                _organization_link(
                    session, app_workspace_id=row.app_workspace_id, tenant_id=row.tenant_id
                )
                if row.app_workspace_id is not None
                else None
            ),
        )
        for row in rows
    ]


def list_landings(
    session: Session, *, tenant_id: uuid.UUID, domain_id: uuid.UUID
) -> list[LandingState]:
    """The domain's landings, each with whether it opens its app right now."""
    _owned_domain(session, tenant_id=tenant_id, domain_id=domain_id)
    return _landing_states(session, domain_id=domain_id)


def set_landing(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    domain_id: uuid.UUID,
    path: str,
    app_workspace_id: uuid.UUID | None,
    opens: str = LANDING_OPENS_APP,
) -> TenantDomainLanding:
    """Map ``path`` on the domain to the app or the Apps page, replacing what was there.

    The domain must be verified. An app must be the tenant's own, live, and
    published with organization access; the Apps page names no app. The
    caller commits.
    """
    canonical = normalize_landing_path(path)
    domain = _owned_domain(session, tenant_id=tenant_id, domain_id=domain_id)
    if domain.verification_status != "verified":
        raise InvalidLandingError("verify the domain before choosing what it opens")
    if opens == LANDING_OPENS_APPS_PAGE:
        if app_workspace_id is not None:
            raise InvalidLandingError("the Apps page names no app")
        target: uuid.UUID | None = None
    elif opens == LANDING_OPENS_APP:
        workspace = session.get(AppWorkspace, app_workspace_id) if app_workspace_id else None
        if (
            workspace is None
            or workspace.tenant_id != tenant_id
            or workspace.archived_at is not None
        ):
            raise LookupError("app not found")
        if _organization_link(session, app_workspace_id=workspace.id, tenant_id=tenant_id) is None:
            raise InvalidLandingError(
                "publish the app with access for people in this organization first"
            )
        target = workspace.id
    else:
        raise InvalidLandingError("a landing opens an app or the Apps page")
    row = session.scalar(
        select(TenantDomainLanding).where(
            col(TenantDomainLanding.domain_id) == domain_id,
            col(TenantDomainLanding.path) == canonical,
        )
    )
    if row is None:
        row = TenantDomainLanding(
            tenant_id=tenant_id,
            domain_id=domain_id,
            path=canonical,
            opens=opens,
            app_workspace_id=target,
        )
    else:
        row.opens = opens
        row.app_workspace_id = target
    session.add(row)
    try:
        session.flush()
    except IntegrityError as exc:
        session.rollback()
        raise InvalidLandingError(f"{canonical} was just mapped by someone else; reload") from exc
    return row


def remove_landing(
    session: Session, *, tenant_id: uuid.UUID, domain_id: uuid.UUID, landing_id: uuid.UUID
) -> bool:
    row = session.get(TenantDomainLanding, landing_id)
    if row is None or row.tenant_id != tenant_id or row.domain_id != domain_id:
        return False
    session.delete(row)
    session.flush()
    return True


def resolve_landings(session: Session, *, domain_id: uuid.UUID) -> list[ResolvedLanding]:
    """Every landing of a domain that opens something now: the Apps page, or an
    app currently published for its organization."""
    return [
        ResolvedLanding(path=state.row.path, opens=state.row.opens, link=state.link)
        for state in _landing_states(session, domain_id=domain_id)
        if state.live
    ]


__all__ = [
    "RESERVED_SEGMENTS",
    "InvalidLandingError",
    "LandingState",
    "OrganizationApp",
    "ResolvedLanding",
    "list_landings",
    "normalize_landing_path",
    "organization_apps",
    "remove_landing",
    "resolve_landings",
    "set_landing",
]
