"""Bounded delivery for token-scoped graph artifacts."""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException, status
from fastapi.responses import JSONResponse, Response
from sqlmodel import Session

from backend.api.network.binary_delivery import (
    http_response_for_body,
    stored_artifact_body,
)
from backend.core.network.projections.binary.constants import (
    NETWORK_GRAPH_BINARY_CONTENT_TYPE,
    NETWORK_GRAPH_BINARY_FORMAT,
)
from backend.core.network.projections.binary.requests import (
    _stored_output_is_current,
    artifact_request_metadata,
    enqueue_network_graph_artifact_request,
)
from backend.models.projects.projects import Project
from backend.modules.object_storage.factory import get_object_storage


def public_graph_binary_response(
    session: Session,
    *,
    scope: Any,
    mode: str,
    if_none_match: str | None,
) -> Response:
    """Queue a cold public artifact or stream its completed object."""

    project = session.get(Project, scope.publication.project_id)
    if project is None or project.tenant_id != scope.publication.tenant_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="embed not found")
    request = enqueue_network_graph_artifact_request(
        session,
        project=project,
        projection=scope.projection,
        variant=mode,
        request_kind="public",
        token_id=scope.token.id,
        include_labels=False,
        color_property=None,
        space="projection",
        max_nodes=None,
        max_edges=None,
        bbox=None,
        filters=None,
        project_branch_id=scope.publication.project_branch_id,
    )
    headers = {
        "Access-Control-Allow-Origin": "*",
        "Cache-Control": "private, no-cache",
        "X-Content-Type-Options": "nosniff",
        "X-Lodge-Network-Graph-Format": NETWORK_GRAPH_BINARY_FORMAT,
    }
    if request.status == "succeeded" and _stored_output_is_current(request):
        artifact = {
            "blob_key": request.blob_key,
            "byte_size": request.byte_size,
        }
        body = stored_artifact_body(artifact, tenant_id=scope.publication.tenant_id)
        digest = request.sha256
        if not isinstance(digest, str):
            raise RuntimeError("public graph artifact has no digest")
        metadata = artifact_request_metadata(request)
        headers.update(
            {
                "ETag": f'"{digest}"',
                "X-Lodge-Network-Graph-Sha256": digest,
                "X-Lodge-Network-Graph-Nodes": str(metadata.get("node_count") or 0),
                "X-Lodge-Network-Graph-Edges": str(metadata.get("edge_count") or 0),
                "Content-Length": str(body.size),
            }
        )
        if _etag_matches(if_none_match, digest):
            return Response(content=b"", status_code=status.HTTP_304_NOT_MODIFIED, headers=headers)
        return http_response_for_body(
            body,
            status_code=status.HTTP_200_OK,
            media_type=NETWORK_GRAPH_BINARY_CONTENT_TYPE,
            headers=headers,
            storage=get_object_storage(),
        )
    if request.status == "failed":
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={
                "message": "public graph artifact failed",
                "artifact_request": artifact_request_metadata(request),
            },
            headers={**headers, "Retry-After": "5"},
        )
    if request.status == "cancelled":
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={
                "message": "public graph artifact preparation was cancelled",
                "artifact_request": artifact_request_metadata(request),
            },
            headers=headers,
        )
    return JSONResponse(
        status_code=status.HTTP_202_ACCEPTED,
        content={
            "message": "public graph artifact is being prepared",
            "artifact_request": artifact_request_metadata(request),
        },
        headers={**headers, "Retry-After": "3"},
    )


def _etag_matches(value: str | None, digest: str) -> bool:
    if not value:
        return False
    return any(
        candidate.strip().removeprefix("W/").strip('"') == digest
        for candidate in value.split(",")
    )


__all__ = ["public_graph_binary_response"]
