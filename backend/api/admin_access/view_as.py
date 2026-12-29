"""View-as: an administrator sees a project exactly as someone else would.

Starting, ending and reading a session are browser-only: a session's secret
is handed to the person who started it and stands for them, so an API key or
service account cannot start one, and the routes are excluded from the public
API manifest. While the browser presents the secret, every request runs as the
viewed person, read only, and is recorded (see
``backend.modules.permissions.view_as.guard``). These routes themselves are
never called with the secret: the browser sends it to project routes only.
"""

from __future__ import annotations

import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlmodel import Session, col, select

from backend.api.admin_access.change_sets import load_project
from backend.api.admin_access.common import accountable_actor, audit
from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import get_session
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import main_branch_scope_for_person_owned_row
from backend.models.access.view_as import AccessViewEvent, AccessViewSession
from backend.models.workspaces.app_publications import PublicAppPublication
from backend.modules.permissions.data_access import work
from backend.modules.permissions.view_as import personas, sessions
from backend.modules.permissions.view_as.invited import linked_guests
from backend.modules.permissions.view_as.subjects import (
    MAX_CLAIMS,
    MAX_LINKED,
    Subject,
    SubjectError,
)
from backend.modules.public_apps import publication_link_token
from backend.workers.access_governance import kick_access_governance, kick_view_as

router = APIRouter()

MAX_GROUPS = 50
RECENT_SESSIONS = 50


class SubjectBody(BaseModel):
    model_config = {"extra": "forbid"}

    kind: Literal["user", "guest", "hypothetical_member", "hypothetical_guest"]
    subject_id: str | None = Field(default=None, min_length=1, max_length=200)
    role_id: uuid.UUID | None = None
    entity_ids: list[uuid.UUID] = Field(default_factory=list, max_length=MAX_LINKED)
    group_ids: list[uuid.UUID] = Field(default_factory=list, max_length=MAX_GROUPS)
    claims: dict[str, str | int | float | bool] = Field(default_factory=dict, max_length=MAX_CLAIMS)
    publication_id: uuid.UUID | None = None

    def subject(self) -> Subject:
        return Subject(
            kind=self.kind,
            subject_id=self.subject_id,
            role_id=self.role_id,
            entity_ids=tuple(dict.fromkeys(self.entity_ids)),
            group_ids=tuple(dict.fromkeys(self.group_ids)),
            claims=dict(self.claims),
            publication_id=self.publication_id,
        )


class StartRequest(BaseModel):
    model_config = {"extra": "forbid"}

    subject: SubjectBody | None = None
    persona_id: uuid.UUID | None = None


def _subject_error(exc: SubjectError) -> HTTPException:
    return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc))


def _own_session(
    session: Session, project_id: uuid.UUID, session_id: uuid.UUID, admin_id: uuid.UUID
) -> AccessViewSession:
    row = session.get(AccessViewSession, session_id)
    if row is None or row.project_id != project_id or row.admin_user_id != admin_id:
        raise HTTPException(status_code=404, detail="View-as session not found")
    return row


def _app_path(session: Session, row: AccessViewSession) -> str | None:
    """Where the viewed person opens the published app the session reads through."""
    if row.publication_id is None:
        return None
    publication = session.get(PublicAppPublication, row.publication_id)
    if publication is None or publication.revoked_at is not None:
        return None
    token = publication_link_token(publication)
    return f"/a/{token}" if token else None


def _preparation(session: Session, row: AccessViewSession) -> str | None:
    """Whether a preparing session's step is still queued or already running."""
    if row.status != "preparing" or row.job_id is None:
        return None
    job = work.get_job(session, row.project_id, row.job_id)
    return str(job["status"]) if job else None


def _session_json(session: Session, row: AccessViewSession) -> dict[str, Any]:
    return {
        **sessions.as_json(row),
        "app_path": _app_path(session, row),
        "preparation": _preparation(session, row),
    }


@router.post("/projects/{project_id}/view-as", status_code=status.HTTP_201_CREATED)
def start_view_as(
    project_id: uuid.UUID,
    body: StartRequest,
    user: AuthUser = Depends(require_tenant_capability("access.rules.write")),
) -> dict[str, Any]:
    """Start viewing the project as someone. The returned token is shown only once."""
    actor = accountable_actor(user)
    # The session is the administrator's own, whichever branch they have open.
    with main_branch_scope_for_person_owned_row(), get_session() as session:
        project = load_project(session, project_id, user)
        if body.subject is not None and body.persona_id is None:
            subject = body.subject.subject()
        elif body.persona_id is not None and body.subject is None:
            persona = personas.get_persona(session, project, body.persona_id)
            if persona is None:
                raise HTTPException(status_code=404, detail="Persona not found")
            subject = Subject.of(persona)
        else:
            raise HTTPException(status_code=422, detail="Name exactly one person or one persona.")
        try:
            started = sessions.start(
                session, project, actor.user_id, subject, persona_id=body.persona_id
            )
        except SubjectError as exc:
            raise _subject_error(exc) from None
        audit(
            session,
            user,
            "access.view_as.started",
            "access_view_session",
            started.row.id,
            {"project_id": str(project_id), "label": started.row.label, **subject.as_json()},
        )
        session.commit()
        session.refresh(started.row)
        result = {**_session_json(session, started.row), "token": started.token}
    kick_view_as(started.job_id)
    return result


@router.get("/projects/{project_id}/view-as", status_code=status.HTTP_200_OK)
def list_view_as(
    project_id: uuid.UUID,
    user: AuthUser = Depends(require_tenant_capability("access.rules.read")),
) -> dict[str, Any]:
    """Recent view-as sessions with how many requests each made, and the live apps."""
    with get_session() as session:
        project = load_project(session, project_id, user)
        rows = session.exec(
            select(AccessViewSession)
            .where(AccessViewSession.project_id == project_id)
            .order_by(col(AccessViewSession.started_at).desc())
            .limit(RECENT_SESSIONS)
        ).all()
        counts = dict(
            session.exec(
                select(AccessViewEvent.session_id, func.count())
                .where(col(AccessViewEvent.session_id).in_([row.id for row in rows]))
                .group_by(col(AccessViewEvent.session_id))
            ).all()
        )
        listed = [
            sessions.as_json(
                row,
                label=sessions.reader_label(session, project, row),
                events=counts.get(row.id, 0),
            )
            for row in rows
        ]
        apps = session.exec(
            select(PublicAppPublication)
            .where(
                PublicAppPublication.project_id == project_id,
                col(PublicAppPublication.revoked_at).is_(None),
            )
            .order_by(col(PublicAppPublication.display_name))
        ).all()
        guests = linked_guests(session, project_id, project.tenant_id)
    return {
        "sessions": listed,
        "apps": [
            {"id": str(app.id), "name": app.display_name, "workspace_id": str(app.app_workspace_id)}
            for app in apps
        ],
        "guests": guests,
    }


@router.get("/projects/{project_id}/view-as/{session_id}", status_code=status.HTTP_200_OK)
def get_view_as(
    project_id: uuid.UUID,
    session_id: uuid.UUID,
    user: AuthUser = Depends(require_tenant_capability("access.rules.write")),
) -> dict[str, Any]:
    """One of your sessions: whether it is ready, and where to open its app."""
    actor = accountable_actor(user)
    with get_session() as session:
        load_project(session, project_id, user)
        row = _own_session(session, project_id, session_id, actor.user_id)
        return _session_json(session, row)


@router.post("/projects/{project_id}/view-as/{session_id}/end", status_code=status.HTTP_200_OK)
def end_view_as(
    project_id: uuid.UUID,
    session_id: uuid.UUID,
    user: AuthUser = Depends(require_tenant_capability("access.rules.write")),
) -> dict[str, Any]:
    """Stop viewing as someone. The token stops working at once."""
    actor = accountable_actor(user)
    # The session is the administrator's own, whichever branch they have open.
    with main_branch_scope_for_person_owned_row(), get_session() as session:
        load_project(session, project_id, user)
        row = _own_session(session, project_id, session_id, actor.user_id)
        was_open = row.ended_at is None
        sessions.end(session, row)
        audit(
            session,
            user,
            "access.view_as.ended",
            "access_view_session",
            row.id,
            {"project_id": str(project_id), "label": row.label},
        )
        session.commit()
        session.refresh(row)
        result = sessions.as_json(row)
    if was_open:
        kick_access_governance()
    return result


@router.get("/projects/{project_id}/view-as/{session_id}/events", status_code=status.HTTP_200_OK)
def list_view_as_events(
    project_id: uuid.UUID,
    session_id: uuid.UUID,
    limit: int = Query(default=200, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    user: AuthUser = Depends(require_tenant_capability("access.rules.read")),
) -> dict[str, Any]:
    """Every request a session made, newest first, including refused ones."""
    with get_session() as session:
        project = load_project(session, project_id, user)
        row = session.get(AccessViewSession, session_id)
        if row is None or row.project_id != project_id:
            raise HTTPException(status_code=404, detail="View-as session not found")
        total = session.exec(
            select(func.count()).where(AccessViewEvent.session_id == session_id)
        ).one()
        events = session.exec(
            select(AccessViewEvent)
            .where(AccessViewEvent.session_id == session_id)
            .order_by(col(AccessViewEvent.at).desc())
            .offset(offset)
            .limit(limit)
        ).all()
        return {
            "session": sessions.as_json(row, label=sessions.reader_label(session, project, row)),
            "total": int(total),
            "events": [
                {
                    "method": event.method,
                    "path": event.path,
                    "refused": event.refused,
                    "at": event.at.isoformat(),
                    "detail": event.detail,
                }
                for event in events
            ],
        }
