"""Status and operator controls for worker-built graph artifacts."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlmodel import Session, col, select

from backend.api.auth import get_current_user
from backend.api.deps import assert_row_tenant_visible, get_session, verify_project_capability
from backend.core.auth.base import AuthUser
from backend.core.network.projections.binary.requests import (
    artifact_request_metadata,
    cancel_network_graph_artifact_request,
    retry_network_graph_artifact_request,
)
from backend.core.ontology.branch_scope import exact_branch_scope_clause
from backend.models.projects.projects import Project
from backend.models.workspaces.network_graph_artifact_requests import (
    NetworkGraphArtifactRequest,
)

router = APIRouter()


def _authorized_request(
    session: Session,
    request_id: uuid.UUID,
    user: AuthUser,
) -> tuple[NetworkGraphArtifactRequest, bool]:
    request = session.exec(
        select(NetworkGraphArtifactRequest).where(
            col(NetworkGraphArtifactRequest.id) == request_id,
            exact_branch_scope_clause(NetworkGraphArtifactRequest),
        )
    ).one_or_none()
    project = session.get(Project, request.project_id) if request is not None else None
    if request is None or project is None or project.tenant_id != request.tenant_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Artifact request not found",
        )
    # A tenant-scoped caller stays inside their tenant. A caller with no
    # ambient tenant is a system admin and sees every tenant's rows; mapping
    # "no tenant" onto ``tenant_id IS NULL`` made every status, cancel and
    # retry call from a system admin a 404 against a row that plainly existed.
    assert_row_tenant_visible(request.tenant_id, detail="Artifact request not found")
    try:
        verify_project_capability(session, request.project_id, user, "ontology.data.read")
    except HTTPException as exc:
        # A request UUID is not an enumeration oracle. A caller who cannot
        # read the owning project gets the same 404 as a missing or
        # cross-branch request, while unexpected policy/service failures still
        # propagate unchanged.
        if exc.status_code in {status.HTTP_403_FORBIDDEN, status.HTTP_404_NOT_FOUND}:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Artifact request not found",
            ) from exc
        raise
    content_current = True
    if request.variant == "analysis":
        from backend.core.network.projections.viewer_analysis_authority import (
            assert_analysis_request_owner,
        )

        content_current = assert_analysis_request_owner(session, request)
    return request, content_current


def _metadata(request: NetworkGraphArtifactRequest, content_current: bool) -> dict:
    result = artifact_request_metadata(request)
    if not content_current:
        # Cancellation remains available after access changes, while counts,
        # hashes and provider errors retain their original input requirements.
        result.update(
            stage="access_changed",
            rows_processed=None,
            rows_total=None,
            last_error=None,
            sha256=None,
            byte_size=None,
            node_count=None,
            edge_count=None,
        )
    return result


@router.get("/graph/binary/artifact-requests/{request_id}")
def get_graph_artifact_request(
    request_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> dict:
    with get_session() as session:
        request, content_current = _authorized_request(session, request_id, user)
        # Keep the route's read boundary explicit for the API inventory; the
        # scoped loader also checks it before returning, so this does not widen
        # access if the helper is reused by another control route.
        verify_project_capability(session, request.project_id, user, "ontology.data.read")
        return {"artifact_request": _metadata(request, content_current)}


@router.post(
    "/graph/binary/artifact-requests/{request_id}/cancel",
    status_code=status.HTTP_202_ACCEPTED,
)
def cancel_graph_artifact_request(
    request_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> dict:
    with get_session() as session:
        request, content_current = _authorized_request(session, request_id, user)
        verify_project_capability(
            session,
            request.project_id,
            user,
            "ontology.data.read" if request.variant == "analysis" else "ontology.data.write",
        )
        updated_request = cancel_network_graph_artifact_request(
            session,
            request_id=request_id,
            tenant_id=request.tenant_id,
        )
        if updated_request is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Artifact request not found",
            )
        session.commit()
        return {"artifact_request": _metadata(updated_request, content_current)}


@router.post(
    "/graph/binary/artifact-requests/{request_id}/retry",
    status_code=status.HTTP_202_ACCEPTED,
)
def retry_graph_artifact_request(
    request_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> dict:
    with get_session() as session:
        request, content_current = _authorized_request(session, request_id, user)
        verify_project_capability(
            session,
            request.project_id,
            user,
            "ontology.data.read" if request.variant == "analysis" else "ontology.data.write",
        )
        updated_request = retry_network_graph_artifact_request(
            session,
            request_id=request_id,
            tenant_id=request.tenant_id,
        )
        if updated_request is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Artifact request not found",
            )
        session.commit()
        return {"artifact_request": _metadata(updated_request, content_current)}


__all__ = ["router"]
