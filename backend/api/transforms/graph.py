"""Project-scoped transform dependency graph routes."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    verify_project_access,
    verify_project_export_controls,
)
from backend.api.transforms.contracts import (
    DependencyGraphEdgeOut,
    DependencyGraphNodeOut,
    DependencyGraphResponse,
)
from backend.core.auth.base import AuthUser
from backend.modules.transforms.dependency_graph import build_dependency_graph

router = APIRouter(prefix="/projects/{project_id}/transforms", tags=["transforms"])


@router.get(
    "/dependency-graph",
    response_model=DependencyGraphResponse,
)
def get_transform_dependency_graph(
    project_id: uuid.UUID,
    include_archived: bool = Query(default=False),
    user: AuthUser = Depends(get_current_user),
) -> DependencyGraphResponse:
    """Transform-centric DAG of a project."""
    with get_session() as session:
        verify_project_access(session, project_id, user, capability="pipeline.read")
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )
        graph = build_dependency_graph(session, project_id, include_archived=include_archived)
        return DependencyGraphResponse(
            nodes=[
                DependencyGraphNodeOut(
                    id=n.id,
                    display_name=n.display_name,
                    kind=n.kind,
                    output_asset_kind=n.output_asset_kind,
                    output_asset_id=n.output_asset_id,
                    schedule_cron=n.schedule_cron,
                    archived_at=n.archived_at,
                )
                for n in graph.nodes
            ],
            edges=[
                DependencyGraphEdgeOut(
                    from_transform_id=e.from_transform_id,
                    to_transform_id=e.to_transform_id,
                    via_asset_kind=e.via_asset_kind,
                    via_asset_id=e.via_asset_id,
                )
                for e in graph.edges
            ],
        )
