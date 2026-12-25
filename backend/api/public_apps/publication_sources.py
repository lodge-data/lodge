"""Declare and describe the source projects of a published app (the publisher's side).

Hosted publications and external app registrations share this. A publisher asks
for source projects in the request that publishes the app, or later with
``PUT /app-workspaces/{id}/publication/sources`` (an external app's registration
and update carry ``source_project_ids`` too). Each one
must be a project the publisher reads (``project.read``); it stays pending
until its owners approve it, which ``source_routes`` serves.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from fastapi import HTTPException, Request
from pydantic import BaseModel, Field
from sqlmodel import Session

from backend.core.auth.base import AuthUser
from backend.core.authz.resolver import has_capability
from backend.core.ops.audit_log import record_event
from backend.models.projects.projects import Project
from backend.models.workspaces.app_publication_sources import PublicationSourceProject
from backend.modules.assets import AssetKind
from backend.modules.public_apps.sources import (
    APP_HOSTED,
    MAX_SOURCE_PROJECTS,
    SourceOwner,
    SourceProjectRefused,
    app_sources,
    approved_source_projects,
    declare_sources,
    live_source_projects,
)


class PublicAppSourceRead(BaseModel):
    """One source project of a publication, and where its approval stands."""

    project_id: uuid.UUID
    #: The project's name, only when the caller can read the project.
    project_name: Optional[str]
    #: ``pending`` (waiting for the project's managers), ``approved`` or ``revoked``.
    status: str
    approved_at: Optional[datetime]
    revoked_at: Optional[datetime]
    #: Whether the app reads the project right now: approved, and the publisher
    #: who declared it still reads it.
    reading: bool


class PublicAppSourcesUpdate(BaseModel):
    """The complete list of source projects. A project left out is removed."""

    model_config = {"extra": "forbid"}

    source_project_ids: list[uuid.UUID] = Field(max_length=MAX_SOURCE_PROJECTS)


def source_reads(session: Session, owner: SourceOwner, user: AuthUser) -> list[PublicAppSourceRead]:
    live = set(
        approved_source_projects(
            session,
            publication_id=owner.id,
            project_id=owner.project_id,
            tenant_id=owner.tenant_id,
        )
    )
    reads = []
    for source in app_sources(session, owner):
        project = (
            session.get(Project, source.source_project_id)
            if has_capability(session, source.source_project_id, user, "project.read")
            else None
        )
        reads.append(
            PublicAppSourceRead(
                project_id=source.source_project_id,
                project_name=project.name if project is not None else None,
                status=source.status,
                approved_at=source.approved_at,
                revoked_at=source.revoked_at,
                reading=source.source_project_id in live,
            )
        )
    return reads


def viewer_source_project_ids(
    session: Session, owner: SourceOwner, user: AuthUser
) -> list[uuid.UUID]:
    """The sources the app reads right now that ``user`` reads too.

    These are what the App Workspace preview lets the app read as the signed-in
    person: the same owner-approved, releasable sources a public viewer gets, less
    any project of another tenant or one the person may not read. The reads
    themselves still go through the ordinary routes, which check the person again.
    """
    readable = []
    for project_id in live_source_projects(
        session, app_id=owner.id, project_id=owner.project_id, tenant_id=owner.tenant_id
    ):
        project = session.get(Project, project_id)
        if (
            project is not None
            and project.tenant_id == owner.tenant_id
            and has_capability(session, project_id, user, "project.read")
        ):
            readable.append(project_id)
    return readable


def _ids(rows: list[PublicationSourceProject]) -> list[str]:
    return sorted(str(row.source_project_id) for row in rows)


def apply_sources(
    session: Session,
    request: Request,
    *,
    user: AuthUser,
    actor_id: uuid.UUID,
    owner: SourceOwner,
    target_id: str,
    requested: list[uuid.UUID],
) -> None:
    """Make the app's sources ``requested``; the caller must read every one.

    Raises 422 for a project that is not a readable, releasable project of the
    app's organization. The caller commits.
    """
    try:
        changed, removed = declare_sources(
            session,
            owner=owner,
            requested=requested,
            actor_id=actor_id,
            can_read=lambda project_id: has_capability(session, project_id, user, "project.read"),
        )
    except SourceProjectRefused as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if not changed and not removed:
        return
    record_app_change(
        session,
        request,
        user=user,
        owner=owner,
        target_id=target_id,
        event_type="public_app.sources_changed",
        details={"requested": _ids(changed), "removed": _ids(removed)},
    )


def record_app_change(
    session: Session,
    request: Request,
    *,
    user: AuthUser,
    owner: SourceOwner,
    target_id: str,
    event_type: str,
    details: dict[str, Any],
) -> None:
    """Audit a change to what a published app reads (``required``: no change
    commits without its record)."""

    record_event(
        session=session,
        event_type=event_type,
        actor=user,
        target_type=AssetKind.APP_WORKSPACE.value if owner.kind == APP_HOSTED else "external_app",
        target_id=target_id,
        ip_address=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
        details={
            **({"api_key_id": str(user.api_key_id)} if user.api_key_id else {}),
            "app_kind": owner.kind,
            "app_id": str(owner.id),
            **details,
        },
        required=True,
    )


__all__ = [
    "PublicAppSourceRead",
    "PublicAppSourcesUpdate",
    "apply_sources",
    "record_app_change",
    "source_reads",
    "viewer_source_project_ids",
]
