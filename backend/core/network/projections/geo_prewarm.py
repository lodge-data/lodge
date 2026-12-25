"""Prepare bounded, recently requested world map views during closeout."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import cast, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Session, col, select

from backend.core.network.projections.binary import (
    GEO_WORLD_BBOX,
    GEO_WORLD_WINDOW_MAX_EDGES,
    GEO_WORLD_WINDOW_MAX_NODES,
    ensure_network_graph_binary_window_artifact,
    window_budget_for_projection,
)
from backend.core.network.projections.binary.requests import request_filters
from backend.core.network.projections.binary.window_filters import GeoWindowFilters
from backend.core.network.projections.windows.space import SPACE_LNGLAT
from backend.core.ontology.branch_visibility import owned_by_clause
from backend.models.workspaces.network_graph_artifact_requests import NetworkGraphArtifactRequest
from backend.models.workspaces.network_graph_projections import NetworkGraphProjection

logger = logging.getLogger(__name__)
PREWARM_VIEW_LIMIT = 3
PREWARM_MAX_AGE = timedelta(days=7)


@dataclass(frozen=True)
class WorldView:
    include_labels: bool = True
    color_property: str | None = None
    filters: GeoWindowFilters | None = None

    def key(self) -> tuple[bool, str | None, str]:
        return (
            self.include_labels,
            self.color_property,
            self.filters.cache_token() if self.filters else "",
        )


def _recently_requested_views(
    session: Session, *, projection: NetworkGraphProjection
) -> list[WorldView]:
    request = NetworkGraphArtifactRequest
    rows = session.exec(
        select(request)
        .where(
            request.project_id == projection.project_id,
            request.projection_id == projection.id,
            col(request.tenant_id).is_not_distinct_from(projection.tenant_id),
            owned_by_clause(request, projection.project_branch_id),
            request.request_kind == "internal",
            request.variant == "window",
            request.space == SPACE_LNGLAT,
            request.max_nodes == GEO_WORLD_WINDOW_MAX_NODES,
            cast(request.bbox_json, JSONB) == list(GEO_WORLD_BBOX),
            func.coalesce(cast(request.filters_json, JSONB)["center_entity_ids"].astext, "[]")
            == "[]",
            col(request.created_at) >= datetime.now(timezone.utc) - PREWARM_MAX_AGE,
        )
        .order_by(col(request.created_at).desc(), col(request.id).desc())
        .limit(PREWARM_VIEW_LIMIT * 8)
    ).all()
    seen = {WorldView().key()}
    views: list[WorldView] = []
    for row in rows:
        try:
            filters = request_filters(row)
            if filters and filters.center_entity_ids:
                continue
            view = WorldView(row.include_labels, row.color_property, filters)
            key = view.key()
        except (AttributeError, TypeError, ValueError):
            logger.warning("Skipping malformed world map request %s", row.id)
            continue
        if key in seen:
            continue
        seen.add(key)
        views.append(view)
        if len(views) == PREWARM_VIEW_LIMIT:
            break
    return views


def prewarm_network_graph_geo_world_artifact(
    session: Session,
    *,
    projection: NetworkGraphProjection,
    progress_callback: Callable[..., None] | None = None,
    commit: Callable[[], None] | None = None,
) -> None:
    """Publish the default world and up to three recently requested variants.

    Use this revision's effective budget, never the old request's clamped
    edge count. Commit every artifact to release its projection row lock
    before building the next. Placement was refreshed during materialization.
    """
    if not 0 < projection.geo_node_count <= GEO_WORLD_WINDOW_MAX_NODES:
        return
    views = [WorldView(), *_recently_requested_views(session, projection=projection)]
    max_nodes, max_edges = window_budget_for_projection(
        projection, max_nodes=GEO_WORLD_WINDOW_MAX_NODES, max_edges=GEO_WORLD_WINDOW_MAX_EDGES
    )
    for index, view in enumerate(views):
        if progress_callback is not None:
            progress_callback(
                "geo_world_artifact",
                items=index,
                total=len(views),
                current_sql="network_graph_projection_geo_world_artifact",
            )
        ensure_network_graph_binary_window_artifact(
            session,
            projection=projection,
            max_nodes=max_nodes,
            max_edges=max_edges,
            include_labels=view.include_labels,
            space=SPACE_LNGLAT,
            bbox=GEO_WORLD_BBOX,
            color_property=view.color_property,
            filters=view.filters,
            return_data=False,
            refresh_placement=False,
        )
        if commit is not None:
            commit()
    if progress_callback is not None:
        progress_callback(
            "geo_world_artifact",
            items=len(views),
            total=len(views),
            current_sql="network_graph_projection_geo_world_artifact",
            force=True,
        )
