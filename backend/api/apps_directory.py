"""The signed-in person's Apps page: every app they can open, across projects.

    GET /api/apps

Nothing here is stored or curated; each entry is an app whose own access
admits the caller right now:

* Hosted apps of the caller's organization in ``organization`` or
  ``guest_link`` mode that admit them as themselves, opened at their hosted
  link (``app_directory.member_hosted_apps``, the Lodge-session exchange's rule).
* Every unarchived app of each project where the caller may read apps, as the
  project's app list shows it, opened in the native runner. An app with a
  hosted entry above is listed once, at its hosted link.

``platform`` says whether the caller works in the Lodge platform as well
(they can change something in a project, or administer the organization), so
the page offers a way back to it and signing in lands there; everyone else
lands on this page.

``thumbnail_url`` is the app's latest captured screenshot, given only for an
app of a project the caller reads apps in. Captures are rendered by the
snapshotter as a system administrator, so the pixels may show records the
caller cannot read: they go only where the screenshot route already serves
them (project members holding ``asset.read.metadata``), never to people who
reach the app only through its organization access.
"""

from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlmodel import col, select

from backend.api.auth import get_current_user
from backend.api.auth.tenant_capabilities import is_administrator
from backend.api.public_apps.app_directory import (
    HostedApp,
    member_hosted_apps,
    organization_name,
)
from backend.core.auth.base import AuthUser
from backend.core.auth.project_access import visible_project_ids
from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.core.authz.resolver import resolve_project_authz
from backend.core.db.session import get_session
from backend.core.ontology.branch_scope import branch_scope_clause
from backend.core.policies.project_policy import (
    ProjectPolicyError,
    ProjectPolicyOperation,
    enforce_project_policy,
)
from backend.models.projects.projects import Project
from backend.models.workspaces.app import AppWorkspace
from backend.modules.app_workspaces.run_path import app_run_path
from backend.modules.assets import AssetKind
from backend.modules.assets.workspace_enrichment import load_screenshot_map

router = APIRouter(prefix="/apps", tags=["apps"])

#: What a project viewer holds; anything beyond it means the caller changes things.
_READ_ONLY = BUILTIN_ROLE_CAPABILITIES["viewer"]


class AppEntry(BaseModel):
    #: The app workspace's id.
    id: str
    name: str
    description: str | None
    #: A ``data:image/`` URL, or ``None``.
    logo: str | None
    project_id: str
    project_name: str | None
    #: ``hosted`` opens the published app; ``runner`` opens the project's app.
    opens: Literal["hosted", "runner"]
    #: The path to open, on this host.
    href: str
    #: The app's latest screenshot, for project members only; ``None`` otherwise.
    thumbnail_url: str | None = None


class AppsDirectoryRead(BaseModel):
    organization: str | None
    display_name: str
    email: str | None
    platform: bool
    apps: list[AppEntry]


def _full_session(user: AuthUser) -> bool:
    """A person signed in to Lodge, not a key, an agent, or a scoped token."""
    return (
        user.principal_kind == "user"
        and not user.public_app_viewer
        and user.granted_scopes is None
        and user.granted_project_ids is None
        and user.api_key_id is None
        and not user.force_password_change
    )


def _screenshots(session, apps: list[AppWorkspace]) -> dict[uuid.UUID, str]:
    """The served screenshot URL of each app that has a capture, per project."""

    by_project: dict[uuid.UUID, list[tuple[str, uuid.UUID]]] = {}
    for app in apps:
        by_project.setdefault(app.project_id, []).append((AssetKind.APP_WORKSPACE.value, app.id))
    return {
        app_id: url
        for project_id, refs in by_project.items()
        for (_kind, app_id), (url, _captured) in load_screenshot_map(
            session, refs, project_id=project_id
        ).items()
    }


def _works_in_platform(session, user: AuthUser, project_ids: set[uuid.UUID]) -> bool:
    """Whether the caller changes something in a project, or administers the organization."""

    if is_administrator(user):
        return True
    for project_id in project_ids:
        authz = resolve_project_authz(session, project_id, user)
        if authz is not None and set(authz.capabilities) - _READ_ONLY:
            return True
    return False


def _project_apps(
    session, user: AuthUser, project_ids: set[uuid.UUID]
) -> tuple[list[AppWorkspace], dict[uuid.UUID, str], dict[uuid.UUID, str]]:
    """Apps of the projects where the caller may read apps, their projects' names,
    and their screenshots."""

    readable: list[uuid.UUID] = []
    for project_id in project_ids:
        authz = resolve_project_authz(session, project_id, user)
        if authz is None or "app.read" not in authz.capabilities:
            continue
        try:
            enforce_project_policy(
                session,
                project_id=project_id,
                operation=ProjectPolicyOperation.ASSET_READ_METADATA,
                actor=user,
            )
        except ProjectPolicyError:
            continue
        readable.append(project_id)
    if not readable:
        return [], {}, {}
    names = dict(
        session.exec(select(Project.id, Project.name).where(col(Project.id).in_(readable))).all()
    )
    apps = list(
        session.exec(
            select(AppWorkspace).where(
                col(AppWorkspace.project_id).in_(readable),
                col(AppWorkspace.archived_at).is_(None),
                branch_scope_clause(AppWorkspace),
            )
        ).all()
    )
    return apps, names, _screenshots(session, apps)


def _hosted_entry(
    app: HostedApp, project_names: dict[uuid.UUID, str], screenshots: dict[uuid.UUID, str]
) -> AppEntry:
    return AppEntry(
        id=str(app.app_workspace_id),
        name=app.name,
        description=app.description,
        logo=app.logo,
        project_id=str(app.project_id),
        project_name=project_names.get(app.project_id),
        opens="hosted",
        href=f"/a/{app.link}",
        thumbnail_url=screenshots.get(app.app_workspace_id),
    )


def _runner_entry(
    app: AppWorkspace, project_names: dict[uuid.UUID, str], screenshots: dict[uuid.UUID, str]
) -> AppEntry:
    return AppEntry(
        id=str(app.id),
        name=app.name,
        description=app.description,
        logo=None,
        project_id=str(app.project_id),
        project_name=project_names.get(app.project_id),
        opens="runner",
        href=app_run_path(app.project_id, app.id),
        thumbnail_url=screenshots.get(app.id),
    )


@router.get("", response_model=AppsDirectoryRead)
def list_my_apps(
    user: AuthUser = Depends(get_current_user),
    include_apps: bool = Query(
        default=True,
        description="False answers only who the caller is and `platform`, with no apps.",
    ),
) -> AppsDirectoryRead:
    """Every app the signed-in person can open, across their organization."""

    tenant_id = uuid.UUID(str(user.tenant_id)) if user.tenant_id is not None else None
    with get_session() as session:
        project_ids = visible_project_ids(session, user)
        platform = _works_in_platform(session, user, project_ids)
        project_apps, project_names, screenshots = (
            _project_apps(session, user, project_ids) if include_apps else ([], {}, {})
        )
    hosted: list[HostedApp] = []
    if include_apps and tenant_id is not None and _full_session(user):
        hosted = member_hosted_apps(tenant_id=tenant_id, user_id=uuid.UUID(user.user_id))
    hosted_ids = {app.app_workspace_id for app in hosted}
    entries = [_hosted_entry(app, project_names, screenshots) for app in hosted] + [
        _runner_entry(app, project_names, screenshots)
        for app in project_apps
        if app.id not in hosted_ids
    ]
    entries.sort(key=lambda entry: (entry.name.casefold(), entry.id))
    return AppsDirectoryRead(
        organization=organization_name(tenant_id) if tenant_id is not None else None,
        display_name=user.display_name or user.email or "",
        email=user.email,
        platform=platform,
        apps=entries,
    )


__all__ = ["router"]
