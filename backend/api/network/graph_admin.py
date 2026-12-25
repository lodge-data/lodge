"""Administrative network graph routes."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    verify_project_capability,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.api.network.projection_state import (
    _network_projection_meta,
    _projection_status,
)
from backend.core.auth.base import AuthUser
from backend.core.network.projections import (
    load_network_graph_projection,
)
from backend.core.network.projections.binary import color_property_options
from backend.models.projects.projects import Project
from backend.modules.asset_graph.assets.network_graph_projection import (
    enqueue_network_projection_recompute,
)

router = APIRouter()


@router.get("/color-properties")
def get_graph_color_properties(
    project_id: uuid.UUID = Query(...),
    user: AuthUser = Depends(get_current_user),
) -> dict:
    """The properties this project's graph can be coloured by.

    A capability read, so the pane never hardcodes a vocabulary: which
    properties exist, which are magnitudes and which carry too many distinct
    values to be a colour key are all facts about this project's ontology and
    this project's graph, and the only thing that knows them is the server that
    would have to pack them.

    A project with no materialized projection answers with an empty list rather
    than an error. There is no graph to colour yet, the pane still colours by
    type and cluster, and the list is re-read when the projection lands.
    """

    with get_session() as session:
        verify_project_capability(session, project_id, user, "ontology.data.read")
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
        )
    # Keep both authorization and this projection aggregate in FastAPI's
    # worker pool. Neither database read may hold the request loop while
    # another viewer opens a card.
    return _color_properties_response(project_id)


def _color_properties_response(project_id: uuid.UUID) -> dict:
    with get_session() as session:
        project = session.get(Project, project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="Project not found")
        projection = load_network_graph_projection(
            session,
            project_id=project.id,
            tenant_id=project.tenant_id,
        )
        if projection is None:
            return {"properties": []}
        options = color_property_options(session, projection=projection)
    return {
        "properties": [
            {
                "key": option.key,
                "label": option.label,
                "kind": option.kind,
                "colorable": option.colorable,
                "reason": option.reason,
                "distinct_count": option.distinct_count,
            }
            for option in options
        ]
    }


@router.post("/graph/projection/recompute", status_code=status.HTTP_202_ACCEPTED)
def recompute_graph_projection(
    project_id: uuid.UUID = Query(...),
    user: AuthUser = Depends(get_current_user),
) -> dict:
    """Queue a network graph projection recompute; takes ontology.data.write."""
    with get_session() as session:
        verify_project_capability(session, project_id, user, "ontology.data.write")
        verify_project_irb_active(
            session,
            project_id,
            operation=ProjectPolicyOperation.ASSET_MATERIALIZE,
        )
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_MATERIALIZE,
        )
        project = session.get(Project, project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="Project not found")
        execution = enqueue_network_projection_recompute(
            session, project=project, source="manual_network_workspace", immediate=True
        )
        session.flush()
        projection, projection_status, current_signature = _projection_status(
            session,
            project_id=project.id,
            tenant_id=project.tenant_id,
        )
        graph_projection = _network_projection_meta(
            session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            projection=projection,
            status=projection_status,
            current_signature=current_signature,
            can_recompute=True,
            execution=execution,
        )
        session.commit()
    return {"graph_projection": graph_projection}
