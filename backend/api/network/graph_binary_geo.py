"""Geographic graph binary cache delivery."""

from __future__ import annotations

import uuid

from fastapi import HTTPException, status

from backend.api.deps import get_session
from backend.api.network.graph_binary_helpers import (
    _PROJECTION_PREPARING_MESSAGE,
    _artifact_body_if_present,
    _binary_preparing_response,
    _binary_response_payload,
    _binary_window_artifact_for_read,
    _binary_window_preparing_response_if_worker_active,
    _BinaryBody,
    _stale_binary_headers,
)
from backend.api.network.projection_state import (
    _enqueue_projection_recompute,
    _network_projection_meta,
    _projection_status,
)
from backend.core.network.projections.binary import (
    get_network_graph_binary_window_artifact_metadata,
    latest_serviceable_window_artifact,
    window_budget_for_projection,
)
from backend.core.network.projections.binary.exclusion import projection_artifact_exclusion
from backend.core.network.projections.binary.window_filters import GeoWindowFilters
from backend.core.network.projections.inputs_watermark import projection_inputs_as_of
from backend.core.network.projections.windows.space import SPACE_LNGLAT
from backend.models.projects.projects import Project


def _build_geo_binary_graph_response(
    project_id: uuid.UUID,
    *,
    caller_capabilities: frozenset[str],
    include_labels: bool,
    max_nodes: int | None,
    max_edges: int | None,
    bbox: tuple[float, float, float, float] | None,
    if_none_match: str | None,
    accept_encoding: str | None,
    color_property: str | None = None,
    filters: GeoWindowFilters | None = None,
) -> tuple[_BinaryBody, dict[str, str], int]:
    """Serve a packed geographic viewport window.

    The geographic space has ONE artifact shape: a bounded viewport window.
    There is no full, overview or id-map artifact, because the builders behind
    those pack force-layout coordinates and a request that asked for a map
    must never be answered with them. A geographic request therefore always
    carries a viewport and a node budget, and says so with a 422 when it does
    not, rather than silently falling back to the relational artifact.

    No policy decisions are returned or audited from here, and that is not an
    omission: the artifact this serves is cached per projection rather than
    per project, so it cannot carry a per-caller redaction, and it therefore
    contains no policy-carrying entity to decide about. The exclusion happens
    in the builder's node queries; see
    ``binary/builders_geo_window`` for the tradeoff that buys.
    """

    if bbox is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="the geographic space requires min_x/min_y/max_x/max_y",
        )
    if max_nodes is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="the geographic space requires max_nodes",
        )
    window_edges = max_edges if max_edges is not None else max_nodes * 12

    with get_session() as session:
        project = session.get(Project, project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="Project not found")
        projection, projection_status, current_signature = _projection_status(
            session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            validate_freshness=False,
        )
        if projection is not None:
            max_nodes, window_edges = window_budget_for_projection(
                projection, max_nodes=max_nodes, max_edges=window_edges
            )
        can_recompute = "ontology.data.write" in caller_capabilities
        if projection is None or projection_status != "fresh":
            # Any authorized reader may queue the recompute (idempotent via
            # coalescing) — same rationale as the relational path.
            execution = _enqueue_projection_recompute(
                session,
                project=project,
                source=f"network_geographic_binary_{projection_status}",
                reader_poll=True,
            )
            if projection is not None:
                artifact = get_network_graph_binary_window_artifact_metadata(
                    projection,
                    exclusion=projection_artifact_exclusion(session, projection=projection),
                    max_nodes=max_nodes,
                    max_edges=window_edges,
                    include_labels=include_labels,
                    space=SPACE_LNGLAT,
                    bbox=bbox,
                    color_property=color_property,
                    filters=filters,
                )
                if artifact is None:
                    # Nothing CURRENT for this viewport. On a project that
                    # re-materializes on a schedule that is the normal answer,
                    # not the exceptional one: both rotating identities move
                    # faster than a build can be collected, so the exact-key
                    # lookup above misses every time and the pane polls
                    # forever against builds that keep succeeding. Serving the
                    # last good pack of this same view is strictly better than
                    # serving nothing -- the response already carries the
                    # headers that say it is not current, and the caller is
                    # already recomputing.
                    artifact = latest_serviceable_window_artifact(
                        projection,
                        exclusion=projection_artifact_exclusion(session, projection=projection),
                        include_labels=include_labels,
                        space=SPACE_LNGLAT,
                        bbox=bbox,
                        color_property=color_property,
                        filters=filters,
                    )
                payload = _artifact_body_if_present(
                    artifact, tenant_id=projection.tenant_id
                )
                if payload is not None and artifact is not None:
                    extra_headers = _stale_binary_headers(
                        projection_status=projection_status,
                        current_signature=current_signature,
                        execution=execution,
                    )
                    session.commit()
                    return _binary_response_payload(
                        payload,
                        artifact,
                        projection,
                        if_none_match,
                        accept_encoding,
                        extra_headers=extra_headers,
                    )
            graph_projection = _network_projection_meta(
                session,
                project_id=project.id,
                tenant_id=project.tenant_id,
                projection=projection,
                status=projection_status,
                current_signature=current_signature,
                can_recompute=can_recompute,
                execution=execution,
            )
            session.commit()
            return _binary_preparing_response(
                {
                    # The one preparing message the frontend's poll loop
                    # recognizes (networkProjectionStatus.ts matches it
                    # exactly); a distinct geo string rendered as a hard
                    # error with no retry.
                    "message": _PROJECTION_PREPARING_MESSAGE,
                    "graph_projection": graph_projection,
                },
            )
        if projection_inputs_as_of(projection.metadata_json) is None:
            # Built before builds recorded what they read, so it may be missing
            # entities written since (the map's freshness check here is the
            # cheap structural one). Serve it, and queue the build that
            # replaces it; that build records its watermark, so this fires once.
            _enqueue_projection_recompute(
                session,
                project=project,
                source="network_geographic_binary_unwatermarked",
                reader_poll=True,
            )
        preparing_response = _binary_window_preparing_response_if_worker_active(
            session,
            project=project,
            projection=projection,
            projection_status=projection_status,
            current_signature=current_signature,
            caller_capabilities=caller_capabilities,
            max_nodes=max_nodes,
            max_edges=window_edges,
            include_labels=include_labels,
            space=SPACE_LNGLAT,
            bbox=bbox,
            color_property=color_property,
            filters=filters,
        )
        if preparing_response is not None:
            # The queued request row is the answer; the session does not commit on exit.
            session.commit()
            return preparing_response
        payload, artifact, projection = _binary_window_artifact_for_read(
            session,
            projection=projection,
            max_nodes=max_nodes,
            max_edges=window_edges,
            include_labels=include_labels,
            space=SPACE_LNGLAT,
            bbox=bbox,
            color_property=color_property,
            filters=filters,
        )
        session.commit()
        return _binary_response_payload(
            payload,
            artifact,
            projection,
            if_none_match,
            accept_encoding,
        )
