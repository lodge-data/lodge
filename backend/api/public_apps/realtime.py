"""The live-map stream of a published app.

``GET /public-apps/{token}/realtime/operational-map/events`` is the signed-in
operational-map stream (``api.realtime.operational_map``) as the publication's
principal on its project: content-free invalidations ("objects changed",
"incidents changed") that tell a live map which layers to read again. The reads
that follow go through the public read routes, under public disclosure.

A visitor's stream holds one of the publication's admission slots, so it is
bounded: it ends cleanly after ``PUBLIC_STREAM_SECONDS`` and the client resumes
from its last cursor, the way it resumes after any disconnect.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import StreamingResponse

from backend.api.deps import get_session
from backend.api.public_apps.reads import PUBLIC_APP_PREFIX
from backend.api.public_apps.scope import NO_STORE_HEADERS, PublicAppRequest, admitted_public_app
from backend.api.public_apps.type_limits import not_released, released_types
from backend.api.public_apps.wrapping import public_failure
from backend.api.realtime.operational_map import (
    _authorize,
    decode_operational_map_cursor,
    operational_map_stream_response,
    start_operational_map_stream,
)
from backend.core.ontology.branch_scope import current_project_branch_id

#: How long one visitor stream runs before the client reconnects.
PUBLIC_STREAM_SECONDS = 25.0
PUBLIC_STREAM_PATH = "/realtime/operational-map/events"
#: The signed-in path the embedded map requests, which the host maps here.
SOURCE_STREAM_PATH = "/realtime/projects/{project_id}/operational-map/events"

router = APIRouter(prefix=PUBLIC_APP_PREFIX, tags=["public-apps"])


@router.get(
    "/realtime/operational-map/events",
    response_class=StreamingResponse,
    responses={200: {"content": {"text/event-stream": {}}}},
    operation_id="public_app_operational_map_events",
)
def public_operational_map_events(
    request: Request,
    after: str | None = Query(default=None, max_length=512),
    last_event_id: str | None = Header(default=None, alias="Last-Event-ID"),
    app: PublicAppRequest = Depends(admitted_public_app),
) -> StreamingResponse:
    """Stream the live map's invalidations for ``PUBLIC_STREAM_SECONDS``."""

    if released_types(app) is not None:
        # The stream names changes to records of every type.
        raise not_released()
    cursor = decode_operational_map_cursor(after or last_event_id)
    try:
        with app.read_scope():
            branch_id = current_project_branch_id()
            with get_session() as session:
                project = _authorize(session, project_id=app.scope.project_id, user=app.principal)
                tenant_id = project.tenant_id
                cursor = start_operational_map_stream(
                    session,
                    request,
                    project=project,
                    user=app.principal,
                    cursor=cursor,
                    branch_id=branch_id,
                )
    except HTTPException as exc:
        raise public_failure(exc) from exc
    return operational_map_stream_response(
        request,
        project_id=app.scope.project_id,
        tenant_id=tenant_id,
        user=app.principal,
        cursor=cursor,
        branch_id=branch_id,
        scope=app.read_scope,
        max_seconds=PUBLIC_STREAM_SECONDS,
        headers={**NO_STORE_HEADERS, "Cache-Control": "no-store, no-transform"},
    )


def realtime_routes() -> list[dict[str, str]]:
    """The manifest entry of the stream."""

    return [{"method": "GET", "path": PUBLIC_STREAM_PATH, "source_path": SOURCE_STREAM_PATH}]


__all__ = ["PUBLIC_STREAM_SECONDS", "realtime_routes", "router"]
