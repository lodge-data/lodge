"""Token-scoped progress and cancellation of its private graph analysis."""

import uuid

from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse
from sqlmodel import Session

from backend.api.deps import get_session
from backend.api.embeds.public_graph import _public_graph_scope_or_404
from backend.core.network.projections.binary.requests import (
    artifact_request_metadata,
    cancel_network_graph_artifact_request,
)
from backend.models.workspaces.network_graph_artifact_requests import NetworkGraphArtifactRequest
from backend.modules.permissions.disclosure import public_disclosure

router = APIRouter()
_HEADERS = {"Access-Control-Allow-Origin": "*", "Cache-Control": "private, no-store"}


def _public_analysis_request(session: Session, request_id: uuid.UUID, projection_id: uuid.UUID):
    request = session.get(NetworkGraphArtifactRequest, request_id)
    if request is None or request.variant != "analysis" or request.projection_id != projection_id:
        raise HTTPException(status_code=404, detail="Analysis request not found")
    from backend.core.network.projections.viewer_analysis_authority import (
        assert_analysis_request_owner,
    )

    assert_analysis_request_owner(session, request)
    return request


@router.get("/{token}/graph/analysis/{request_id}")
def get_public_analysis(token: str, request_id: uuid.UUID):
    with (
        get_session() as session,
        _public_graph_scope_or_404(session, token) as scope,
        public_disclosure(),
    ):
        request = _public_analysis_request(session, request_id, scope.projection.id)
        return JSONResponse(
            {"artifact_request": artifact_request_metadata(request)}, headers=_HEADERS
        )


@router.post("/{token}/graph/analysis/{request_id}/cancel", status_code=202)
def cancel_public_analysis(token: str, request_id: uuid.UUID):
    with (
        get_session() as session,
        _public_graph_scope_or_404(session, token) as scope,
        public_disclosure(),
    ):
        request = _public_analysis_request(session, request_id, scope.projection.id)
        updated = cancel_network_graph_artifact_request(
            session,
            request_id=request.id,
            tenant_id=request.tenant_id,
        )
        if updated is None:
            raise HTTPException(status_code=404, detail="Analysis request not found")
        session.commit()
        return JSONResponse(
            {"artifact_request": artifact_request_metadata(updated)},
            status_code=202,
            headers=_HEADERS,
        )


def public_analysis_pending(exc: HTTPException, token: str) -> HTTPException:
    if exc.status_code != 202 or not isinstance(exc.detail, dict):
        return exc
    detail = dict(exc.detail)
    if detail.get("code") != "network_analysis_pending":
        return exc
    detail.pop("project_id", None)
    request_id = detail["artifact_request"]["id"]
    detail["status_path"] = f"/embeds/{token}/graph/analysis/{request_id}"
    return HTTPException(status_code=202, detail=detail, headers={**_HEADERS, "Retry-After": "1"})


@router.get("/{token}/graph/type-counts")
def get_public_type_counts(
    token: str,
    kind: str = "entity",
    offset: int = 0,
    limit: int = 100,
):
    from backend.api.network.projection_stats import projected_network_type_page

    if kind not in {"entity", "relationship"} or offset < 0 or not 1 <= limit <= 1000:
        raise HTTPException(status_code=422, detail="Invalid type page")
    with (
        get_session() as session,
        _public_graph_scope_or_404(session, token) as scope,
        public_disclosure(),
    ):
        try:
            page = projected_network_type_page(
                session,
                projection=scope.projection,
                kind=kind,
                offset=offset,
                limit=limit,
            )
        except HTTPException as exc:
            raise public_analysis_pending(exc, token) from exc
        return JSONResponse(page, headers=_HEADERS)
