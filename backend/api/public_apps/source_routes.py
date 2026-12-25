"""A project's managers decide which published apps, hosted or external, may read it.

``GET /projects/{project_id}/publication-source-requests`` lists the live
publications that asked to read the project, and
``POST .../{request_id}/approve`` and ``.../revoke`` decide them. Reading the
list and deciding both take the capability that manages the project's members
(``project.member.manage``): the list names the apps, the projects they were
published from and the people who asked. An approval lets the app's viewers
read this project's records for as long as the publisher keeps read on it. A
revocation, or refusing a pending request, ends that on the next request.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel
from sqlmodel import Session

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    parse_actor,
    verify_project_capability,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.core.auth.base import AuthUser
from backend.core.authz.resolver import has_capability
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ops.audit_log import record_event
from backend.models.access.users import User
from backend.models.workspaces.app_publication_sources import PublicationSourceProject
from backend.modules.public_apps.sources import (
    SourceProjectRefused,
    SourceRequest,
    approve_source,
    project_requests,
    request_for_update,
    revoke_source,
)

router = APIRouter(
    prefix="/projects/{project_id}/publication-source-requests", tags=["public-apps"]
)

SourceRequestStatus = Literal["pending", "approved", "revoked"]


class PublicationSourceRequestOut(BaseModel):
    id: uuid.UUID
    status: str
    #: ``hosted`` (a published App Workspace) or ``external`` (a registered lapp_ app).
    app_kind: str
    #: The publication's id, or the external app registration's id.
    app_id: uuid.UUID
    #: The hosted app's workspace; absent for an external app.
    app_workspace_id: Optional[uuid.UUID]
    app_name: str
    #: The project the app was published or registered from.
    home_project_id: uuid.UUID
    home_project_name: Optional[str]
    requested_by: Optional[uuid.UUID]
    requested_by_name: Optional[str]
    requested_at: datetime
    approved_at: Optional[datetime]
    revoked_at: Optional[datetime]


class PublicationSourceRequestList(BaseModel):
    requests: list[PublicationSourceRequestOut]


def _out(row: SourceRequest) -> PublicationSourceRequestOut:
    return PublicationSourceRequestOut(
        id=row.id,
        status=row.status,
        app_kind=row.app_kind,
        app_id=row.app_id,
        app_workspace_id=row.app_workspace_id,
        app_name=row.app_name,
        home_project_id=row.home_project_id,
        home_project_name=row.home_project_name,
        requested_by=row.requested_by,
        requested_by_name=row.requested_by_name,
        requested_at=row.requested_at,
        approved_at=row.approved_at,
        revoked_at=row.revoked_at,
    )


@router.get("", response_model=PublicationSourceRequestList)
def list_publication_source_requests(
    project_id: uuid.UUID,
    status_filter: Optional[SourceRequestStatus] = Query(default=None),
    user: AuthUser = Depends(get_current_user),
) -> PublicationSourceRequestList:
    """The live apps (hosted or external) that ask to read this project, oldest first."""

    with get_session() as session:
        verify_project_capability(session, project_id, user, "project.member.manage")
        verify_project_export_controls(
            session,
            project_id,
            user=user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )
        rows = project_requests(
            session, project_id, statuses=None if status_filter is None else [status_filter]
        )
        return PublicationSourceRequestList(requests=[_out(row) for row in rows])


def _decide(
    session: Session, project_id: uuid.UUID, request_id: uuid.UUID, user: AuthUser
) -> tuple[PublicationSourceProject, uuid.UUID]:
    verify_project_capability(session, project_id, user, "project.member.manage")
    verify_project_irb_active(
        session, project_id, operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT
    )
    verify_project_export_controls(
        session, project_id, user=user, operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT
    )
    if current_project_branch_id() is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Public apps serve Main. Decide this request from Main.",
        )
    row = request_for_update(session, project_id, request_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Request not found")
    return row, parse_actor(user)


def _audit(
    session: Session,
    request: Request,
    *,
    user: AuthUser,
    event_type: str,
    row: PublicationSourceProject,
) -> None:
    record_event(
        session=session,
        event_type=event_type,
        actor=user,
        target_type="project",
        target_id=str(row.source_project_id),
        ip_address=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
        details={
            **({"api_key_id": str(user.api_key_id)} if user.api_key_id else {}),
            "app_kind": "hosted" if row.publication_id is not None else "external",
            "app_id": str(row.publication_id or row.external_app_id),
            "request_id": str(row.id),
            "requested_by": str(row.added_by) if row.added_by else None,
        },
        required=True,
    )


def _publisher_reads(session: Session, project_id: uuid.UUID, publisher_id: uuid.UUID) -> bool:
    """Whether the person who declared the source is an active user who reads the project."""
    person = session.get(User, publisher_id)
    return (
        person is not None
        and person.is_active
        and has_capability(
            session, project_id, str(person.id), "project.read", is_admin=bool(person.is_admin)
        )
    )


def _result(
    session: Session, project_id: uuid.UUID, request_id: uuid.UUID
) -> PublicationSourceRequestOut:
    for row in project_requests(session, project_id):
        if row.id == request_id:
            return _out(row)
    raise HTTPException(status_code=404, detail="Request not found")


@router.post("/{request_id}/approve", response_model=PublicationSourceRequestOut)
def approve_publication_source_request(
    project_id: uuid.UUID,
    request_id: uuid.UUID,
    request: Request,
    user: AuthUser = Depends(get_current_user),
) -> PublicationSourceRequestOut:
    """Let the app read this project. Takes effect on the app's next request."""

    with get_session() as session:
        row, actor_id = _decide(session, project_id, request_id, user)
        try:
            approve_source(
                session,
                row,
                actor_id=actor_id,
                publisher_reads=lambda publisher: _publisher_reads(session, project_id, publisher),
            )
        except SourceProjectRefused as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        _audit(session, request, user=user, event_type="public_app.source_approved", row=row)
        session.commit()
        return _result(session, project_id, request_id)


@router.post("/{request_id}/revoke", response_model=PublicationSourceRequestOut)
def revoke_publication_source_request(
    project_id: uuid.UUID,
    request_id: uuid.UUID,
    request: Request,
    user: AuthUser = Depends(get_current_user),
) -> PublicationSourceRequestOut:
    """Stop the app reading this project, or refuse a pending request. Takes effect on the
    app's next request, and only the app's publisher can ask again."""

    with get_session() as session:
        row, actor_id = _decide(session, project_id, request_id, user)
        try:
            revoke_source(session, row, actor_id=actor_id)
        except SourceProjectRefused as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        _audit(session, request, user=user, event_type="public_app.source_revoked", row=row)
        session.commit()
        return _result(session, project_id, request_id)


__all__ = ["router"]
