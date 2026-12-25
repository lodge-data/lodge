"""The apps one person can open, for their Apps page.

The list is never stored and never curated: it is every app whose own access
admits the person, decided by the same checks that run when they open it.

* A **guest** sees each ``guest_link`` app they were granted that is live and
  that row security shows them, exactly as a hosted request admits them.
* A **member** sees each hosted app of their organization in ``organization``
  or ``guest_link`` mode that admits them as themselves (the Lodge-session
  exchange's own rule), opened at its hosted link, and every app of the
  projects they may read apps in, opened in the native runner. A hosted app
  in another mode stays out of the hosted list: its link is a capability
  (``link``) or needs the owner's own sign-in (``signed_in``).

Each candidate is resolved by id exactly as its link would be
(``resolve_publication_by_id``: live, released, still bound), then checked
under the person's own read scope, one app at a time.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

from sqlmodel import Session, col, select

from backend.api.public_apps.scope import PublicAppRequest
from backend.core.db.session import get_session
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.tenants.tenants import Tenant
from backend.models.workspaces.app import AppWorkspace
from backend.models.workspaces.app_publications import PublicAppPublication
from backend.models.workspaces.public_app_access import PublicAppAccessPolicy
from backend.modules.guests.app_grants import granted_app_ids
from backend.modules.guests.viewer import AppViewer
from backend.modules.public_apps import PublicAppScope, PublicAppUnavailable
from backend.modules.public_apps.access import (
    ACCESS_GUEST_LINK,
    ACCESS_ORGANIZATION,
    hosted_access_mode,
)
from backend.modules.public_apps.availability import workspace_is_visible
from backend.modules.public_apps.content import stored_logo
from backend.modules.public_apps.service import (
    publication_link_token,
    resolve_publication,
    resolve_publication_by_id,
)
from backend.modules.public_apps.viewer_sessions import active_member, member_viewer

#: Hosted modes a member opens at the app's link, as themselves.
MEMBER_HOSTED_MODES = (ACCESS_ORGANIZATION, ACCESS_GUEST_LINK)


@dataclass(frozen=True)
class HostedApp:
    """A published app the person may open at its hosted link."""

    app_workspace_id: uuid.UUID
    project_id: uuid.UUID
    name: str
    description: str | None
    link: str
    logo: str | None


@dataclass(frozen=True)
class _Candidate:
    publication_id: uuid.UUID
    app_workspace_id: uuid.UUID
    theme: dict[str, Any]


def _candidates(
    session: Session, *, tenant_id: uuid.UUID, modes: tuple[str, ...], only: list[uuid.UUID] | None
) -> list[_Candidate]:
    """Live publications in ``tenant_id`` whose mode is one of ``modes``.

    The app workspace itself is read later, under the person's own read scope.
    """

    statement = (
        select(
            PublicAppPublication.id,
            PublicAppPublication.app_workspace_id,
            PublicAppPublication.theme,
            PublicAppAccessPolicy,
        )
        .outerjoin(
            PublicAppAccessPolicy,
            col(PublicAppAccessPolicy.app_workspace_id)
            == col(PublicAppPublication.app_workspace_id),
        )
        .where(
            col(PublicAppPublication.tenant_id) == tenant_id,
            col(PublicAppPublication.revoked_at).is_(None),
        )
    )
    if only is not None:
        statement = statement.where(col(PublicAppPublication.app_workspace_id).in_(only))
    return [
        _Candidate(
            publication_id=publication_id,
            app_workspace_id=app_workspace_id,
            theme=dict(theme or {}),
        )
        for publication_id, app_workspace_id, theme, policy in session.execute(statement).all()
        if hosted_access_mode(policy) in modes
    ]


def _resolved(candidate: _Candidate) -> tuple[PublicAppScope, str] | None:
    """The candidate's scope and link, resolved as its link would be.

    ``None`` when the link does not open.
    """

    try:
        with get_session() as session:
            scope = resolve_publication_by_id(session, candidate.publication_id)
            row = session.get(PublicAppPublication, candidate.publication_id)
            link = publication_link_token(row) if row is not None else None
    except PublicAppUnavailable:
        return None
    return (scope, link) if link is not None else None


def _admitted(
    candidate: _Candidate, scope: PublicAppScope, link: str, viewer: AppViewer
) -> HostedApp | None:
    """The app as ``viewer`` may open it, or ``None`` when admission would refuse them.

    Row security decides, under the viewer's own read scope, exactly as the
    app's admission does.
    """

    app = PublicAppRequest(scope=scope, token=link, viewer=viewer)
    with app.read_scope(), get_session() as visibility:
        if not workspace_is_visible(visibility, scope):
            return None
        description = visibility.scalar(
            select(AppWorkspace.description).where(col(AppWorkspace.id) == scope.app_workspace_id)
        )
    return HostedApp(
        app_workspace_id=candidate.app_workspace_id,
        project_id=scope.project_id,
        name=scope.app_name,
        description=description,
        link=link,
        logo=stored_logo(candidate.theme),
    )


def _granted(
    tenant_id: uuid.UUID, guest_id: uuid.UUID
) -> Iterator[tuple[_Candidate, PublicAppScope, str]]:
    """The guest's granted ``guest_link`` apps whose links open, oldest grant first."""

    with get_session() as session, tenant_scope(tenant_id):
        granted = granted_app_ids(session, guest_id)
        candidates = (
            {
                candidate.app_workspace_id: candidate
                for candidate in _candidates(
                    session, tenant_id=tenant_id, modes=(ACCESS_GUEST_LINK,), only=granted
                )
            }
            if granted
            else {}
        )
    for app_id in granted:
        candidate = candidates.get(app_id)
        resolved = _resolved(candidate) if candidate is not None else None
        if candidate is not None and resolved is not None:
            yield candidate, *resolved


def guest_apps(*, tenant_id: uuid.UUID, guest_id: uuid.UUID, viewer: AppViewer) -> list[HostedApp]:
    """The granted ``guest_link`` apps that open for this guest now, in grant order."""

    admitted = (_admitted(*resolved, viewer) for resolved in _granted(tenant_id, guest_id))
    return [app for app in admitted if app is not None]


def guest_app(
    *, tenant_id: uuid.UUID, guest_id: uuid.UUID, viewer: AppViewer, link: str
) -> HostedApp | None:
    """The one app at ``link``, when it is on this guest's list: granted, live, admitting them."""

    try:
        with get_session() as session:
            scope = resolve_publication(session, link)
    except PublicAppUnavailable:
        return None
    if (
        scope.tenant_id != tenant_id
        or scope.mode != ACCESS_GUEST_LINK
        or scope.app_workspace_id is None
    ):
        return None
    with get_session() as session, tenant_scope(tenant_id):
        if scope.app_workspace_id not in granted_app_ids(session, guest_id):
            return None
        theme = session.scalar(
            select(PublicAppPublication.theme).where(
                col(PublicAppPublication.id) == scope.publication_id
            )
        )
    candidate = _Candidate(
        publication_id=scope.publication_id,
        app_workspace_id=scope.app_workspace_id,
        theme=dict(theme or {}),
    )
    return _admitted(candidate, scope, link, viewer)


def organization_name(tenant_id: uuid.UUID) -> str | None:
    """The name an organization goes by: its display name, else its name."""

    with get_session() as session:
        tenant = session.get(Tenant, tenant_id)
        return (tenant.display_name or tenant.name) if tenant is not None else None


@dataclass(frozen=True)
class SignInApp:
    """The app a guest's sign-in on their Apps page lands on."""

    app_workspace_id: uuid.UUID
    link: str


def sign_in_app(*, tenant_id: uuid.UUID, guest_id: uuid.UUID) -> SignInApp | None:
    """The live app the guest's Apps page signs them in through: their oldest grant.

    Only the grant and the publication are checked here. What the guest may then
    read, and whether they may read at all (a suspended guest, a minor awaiting
    consent), is decided on each request, as on the app's own page.
    """

    for candidate, _scope, link in _granted(tenant_id, guest_id):
        return SignInApp(app_workspace_id=candidate.app_workspace_id, link=link)
    return None


def member_hosted_apps(*, tenant_id: uuid.UUID, user_id: uuid.UUID) -> list[HostedApp]:
    """Hosted apps of the member's organization that admit them as themselves.

    The caller's own tenant is ``tenant_id``, so the exchange's membership rule
    (an active member of the app's tenant) is one answer for every candidate.
    """

    with get_session() as session, tenant_scope(tenant_id):
        candidates = _candidates(session, tenant_id=tenant_id, modes=MEMBER_HOSTED_MODES, only=None)
    resolved = [
        (candidate, *found)
        for candidate in candidates
        if (found := _resolved(candidate)) is not None
    ]
    if not resolved:
        return []
    with get_session() as session, tenant_scope(tenant_id):
        member = active_member(session, user_id=user_id, scope=resolved[0][1])
    if member is None:
        return []
    admitted = (
        _admitted(candidate, scope, link, member_viewer(member, None, scope))
        for candidate, scope, link in resolved
    )
    return sorted((app for app in admitted if app is not None), key=lambda app: app.name.casefold())


__all__ = [
    "HostedApp",
    "SignInApp",
    "guest_app",
    "guest_apps",
    "member_hosted_apps",
    "organization_name",
    "sign_in_app",
]
