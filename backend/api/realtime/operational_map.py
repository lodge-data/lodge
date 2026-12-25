"""One-way durable operational-map event stream."""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import AbstractContextManager, nullcontext

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import StreamingResponse

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    record_project_disclosure,
    verify_project_capability,
    verify_project_export_controls,
)
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.models.projects.projects import Project
from backend.modules.realtime.operational_map_stream import (
    OperationalMapCursor,
    list_operational_map_invalidations,
    tail_operational_map_cursor,
)

router = APIRouter()

_POLL_SECONDS = 1.0
_KEEPALIVE_SECONDS = 15.0
_REAUTHORIZE_SECONDS = 15.0


@router.get("/projects/{project_id}/operational-map/events")
def stream_operational_map_events(
    project_id: uuid.UUID,
    request: Request,
    after: str | None = Query(default=None, max_length=512),
    last_event_id: str | None = Header(default=None, alias="Last-Event-ID"),
    user: AuthUser = Depends(get_current_user),
) -> StreamingResponse:
    """Stream content-free map invalidations after their transaction commits.

    The cursor names a durable ``domain_events`` row, not process memory. A
    reconnect can therefore resume through an API restart or on another API
    worker without losing a committed invalidation.
    """

    cursor = decode_operational_map_cursor(after or last_event_id)
    branch_id = current_project_branch_id()
    with get_session() as session:
        project = _authorize(session, project_id=project_id, user=user)
        tenant_id = project.tenant_id
        cursor = start_operational_map_stream(
            session, request, project=project, user=user, cursor=cursor, branch_id=branch_id
        )
    return operational_map_stream_response(
        request,
        project_id=project_id,
        tenant_id=tenant_id,
        user=user,
        cursor=cursor,
        branch_id=branch_id,
    )


def decode_operational_map_cursor(raw_cursor: str | None) -> OperationalMapCursor | None:
    if not raw_cursor:
        return None
    try:
        return OperationalMapCursor.decode(raw_cursor)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def start_operational_map_stream(
    session,
    request: Request,
    *,
    project: Project,
    user: AuthUser,
    cursor: OperationalMapCursor | None,
    branch_id: uuid.UUID | None,
) -> OperationalMapCursor:
    """The stream's first cursor (the tail when none was sent), disclosure recorded.

    Commits: read anything else needed from ``project`` before calling.
    """

    if cursor is None:
        cursor = tail_operational_map_cursor(
            session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            project_branch_id=branch_id,
        )
    record_project_disclosure(
        session,
        project_id=project.id,
        actor=user,
        asset_type="operational_map_event_stream",
        details={"content": "invalidation_topics_only"},
        ip_address=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
        operation=ProjectPolicyOperation.REALTIME_READ,
    )
    session.commit()
    return cursor


def operational_map_stream_response(
    request: Request,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    user: AuthUser,
    cursor: OperationalMapCursor,
    branch_id: uuid.UUID | None,
    scope: Callable[[], AbstractContextManager[object]] = nullcontext,
    max_seconds: float | None = None,
    headers: Mapping[str, str] | None = None,
) -> StreamingResponse:
    """The event stream from ``cursor``.

    ``scope`` is entered around every database read: the stream outlives the
    request handler, so an ambient scope the handler entered is gone by the
    time the stream polls. ``max_seconds`` ends the stream cleanly after that
    long, and the client resumes from its last cursor.
    """

    return StreamingResponse(
        _event_stream(
            request=request,
            project_id=project_id,
            tenant_id=tenant_id,
            project_branch_id=branch_id,
            user=user,
            cursor=cursor,
            scope=scope,
            max_seconds=max_seconds,
        ),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "X-Accel-Buffering": "no",
            **(headers or {}),
        },
    )


def _authorize(session, *, project_id: uuid.UUID, user: AuthUser) -> Project:
    verify_project_capability(session, project_id, user, "ontology.data.read")
    verify_project_export_controls(
        session,
        project_id,
        user,
        operation=ProjectPolicyOperation.REALTIME_READ,
    )
    project = session.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    return project


async def _event_stream(
    *,
    request: Request,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    project_branch_id: uuid.UUID | None,
    user: AuthUser,
    cursor: OperationalMapCursor,
    scope: Callable[[], AbstractContextManager[object]] = nullcontext,
    max_seconds: float | None = None,
) -> AsyncIterator[str]:
    current = cursor
    now = time.monotonic()
    ends_at = None if max_seconds is None else now + max_seconds
    next_keepalive = now + _KEEPALIVE_SECONDS
    next_authorization = now + _REAUTHORIZE_SECONDS
    yield _sse("ready", current.encode(), {"cursor": current.encode()})

    while not await request.is_disconnected():
        now = time.monotonic()
        if ends_at is not None and now >= ends_at:
            return
        with scope(), get_session() as session:
            if now >= next_authorization:
                _authorize(session, project_id=project_id, user=user)
                next_authorization = now + _REAUTHORIZE_SECONDS
            invalidations = list_operational_map_invalidations(
                session,
                project_id=project_id,
                tenant_id=tenant_id,
                project_branch_id=project_branch_id,
                after=current,
            )

        if invalidations:
            for invalidation in invalidations:
                current = invalidation.cursor
                yield _sse(
                    "operational-map",
                    current.encode(),
                    invalidation.payload(),
                )
            # A full page may have another page behind it. Read immediately;
            # the bound is per query, not a silent per-connection cap.
            continue

        if now >= next_keepalive:
            yield ": keepalive\n\n"
            next_keepalive = now + _KEEPALIVE_SECONDS
        await asyncio.sleep(_POLL_SECONDS)


def _sse(event: str, event_id: str, payload: dict[str, object]) -> str:
    data = json.dumps(payload, separators=(",", ":"), sort_keys=True)
    return f"id: {event_id}\nevent: {event}\ndata: {data}\n\n"


__all__ = [
    "decode_operational_map_cursor",
    "operational_map_stream_response",
    "router",
    "start_operational_map_stream",
    "stream_operational_map_events",
]
