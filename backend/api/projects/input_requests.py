"""Decision card routes.

Agents (browser session, API key, or MCP) create and read cards. Only a
person signed in to Lodge answers or dismisses one: those two routes are not
in the public API manifest, so the API key boundary already refuses them, and
each route also refuses any programmatic principal itself.
"""

from __future__ import annotations

import uuid
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status

from backend.api.auth import get_current_user
from backend.api.deps import get_session, parse_actor, verify_project_capability
from backend.core.auth.base import AuthUser
from backend.models.agent_input_requests import AgentInputRequest
from backend.models.projects.projects import Project
from backend.modules.agent_input_requests import service
from backend.modules.agent_input_requests.schemas import (
    InputRequestAnswer,
    InputRequestCreate,
    InputRequestRead,
)

router = APIRouter(prefix="/projects/{project_id}/input-requests", tags=["input-requests"])

_NOT_FOUND = "Input request not found"


def _requested_via(request: Request, user: AuthUser) -> str:
    # The MCP server marks its in-process requests on the ASGI scope state,
    # which a client cannot set from outside.
    if getattr(request.state, "lodge_channel", None) == "mcp":
        return "mcp"
    return "api_key" if user.api_key_id is not None else "session"


def _require_person(user: AuthUser) -> None:
    if user.api_key_id is not None or user.granted_scopes is not None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="A person answers decision cards in Lodge. API keys cannot answer them.",
        )


def _project(session, project_id: uuid.UUID) -> Project:
    project = session.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    return project


def _load(session, project: Project, request_id: uuid.UUID) -> AgentInputRequest:
    row = service.get_input_request(session, project=project, request_id=request_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_NOT_FOUND)
    return row


def _read(row: AgentInputRequest) -> InputRequestRead:
    return InputRequestRead(**service.input_request_read(row))


def _forbid_unless_answerer(capabilities: frozenset[str], row, actor_id: uuid.UUID) -> None:
    if not service.can_answer(capabilities, row, actor_id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only a project admin or the person whose agent asked can close this card.",
        )


@router.post("", response_model=InputRequestRead, status_code=status.HTTP_201_CREATED)
def create_input_request(
    project_id: uuid.UUID,
    body: InputRequestCreate,
    request: Request,
    user: AuthUser = Depends(get_current_user),
) -> InputRequestRead:
    """Post a decision card for a person to answer in Lodge."""

    with get_session() as session:
        verify_project_capability(session, project_id, user, "agent.tool.write")
        actor_id = parse_actor(user)
        project = _project(session, project_id)
        try:
            row = service.create_input_request(
                session,
                project=project,
                draft=body,
                requested_by_user_id=actor_id,
                requested_by_api_key_id=user.api_key_id,
                requested_via=_requested_via(request, user),
                conversation_id=None,
                actor=user,
            )
        except service.InputRequestError as exc:
            session.rollback()
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        session.commit()
        session.refresh(row)
        return _read(row)


@router.get("", response_model=list[InputRequestRead])
def list_input_requests(
    project_id: uuid.UUID,
    status_filter: Optional[Literal["pending", "answered", "dismissed"]] = Query(
        default=None, alias="status"
    ),
    limit: int = Query(default=200, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    user: AuthUser = Depends(get_current_user),
) -> list[InputRequestRead]:
    """The project's decision cards, newest first. Page with ``offset``: a
    page shorter than ``limit`` is the last one."""

    with get_session() as session:
        verify_project_capability(session, project_id, user, "agent.use")
        project = _project(session, project_id)
        rows = service.list_input_requests(
            session, project=project, status=status_filter, limit=limit, offset=offset
        )
        return [_read(row) for row in rows]


@router.get("/{request_id}", response_model=InputRequestRead)
def get_input_request(
    project_id: uuid.UUID,
    request_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> InputRequestRead:
    """One decision card, with its answer once a person has answered."""

    with get_session() as session:
        verify_project_capability(session, project_id, user, "agent.use")
        return _read(_load(session, _project(session, project_id), request_id))


@router.post("/{request_id}/answer", response_model=InputRequestRead)
def answer_input_request(
    project_id: uuid.UUID,
    request_id: uuid.UUID,
    body: InputRequestAnswer,
    user: AuthUser = Depends(get_current_user),
) -> InputRequestRead:
    """Answer a decision card. Signed-in people only."""

    _require_person(user)
    with get_session() as session:
        authz = verify_project_capability(session, project_id, user, "agent.tool.write")
        actor_id = parse_actor(user)
        project = _project(session, project_id)
        row = _load(session, project, request_id)
        _forbid_unless_answerer(authz.capabilities, row, actor_id)
        try:
            row = service.answer_input_request(
                session, project=project, row=row, answer=body.answer, user_id=actor_id, actor=user
            )
        except service.InputAnswerError as exc:
            session.rollback()
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except service.InputRequestConflict as exc:
            session.rollback()
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        session.commit()
        session.refresh(row)
        return _read(row)


@router.post("/{request_id}/dismiss", response_model=InputRequestRead)
def dismiss_input_request(
    project_id: uuid.UUID,
    request_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> InputRequestRead:
    """Close a decision card without answering it. Signed-in people only."""

    _require_person(user)
    with get_session() as session:
        authz = verify_project_capability(session, project_id, user, "agent.tool.write")
        actor_id = parse_actor(user)
        project = _project(session, project_id)
        row = _load(session, project, request_id)
        _forbid_unless_answerer(authz.capabilities, row, actor_id)
        try:
            row = service.dismiss_input_request(
                session, project=project, row=row, user_id=actor_id, actor=user
            )
        except service.InputRequestConflict as exc:
            session.rollback()
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        session.commit()
        session.refresh(row)
        return _read(row)
