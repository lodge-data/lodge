"""The network and map reads a published app's visitors reach.

These are the reads the SDK's insight and graph functions make and the reads
the embedded network pane (``EmbeddedNetworkPane``) makes to draw a graph or a
map: graph windows and packed artifacts, entity profiles and briefs, search,
geographic layers (alerts, regions, object states, tracks, structures), the
basemap, overlay and 3D tile proxies, project overlay images, and site-model placements. Each is the
signed-in handler itself, served as the publication's principal on its project
inside public disclosure (``wrapping``), under ``/public-apps/{token}/network``.

Only cancellation of a viewer-owned analysis writes job control state.
The routes beside these that change project data (projection recompute,
artifact retry, space-time searches, spatial clips, geofences,
region attachment, site-model uploads and reviews) are not registered, and
neither are mapping sources, which draw raw table rows outside the ontology's
policies.

A packed graph artifact is cached per projection and shared by every reader,
so it holds only open records and cannot be filtered per visitor. A public read
also requires the ``embed`` operation, which the shared artifact cannot follow.
So a project whose graph is restricted now (a restricted entity, relationship or
projection, a protected property, an operation restriction, a record hold, or an
enabled classification rule) is refused the packed artifact
(``public_graph_release``) with a 409 that says so, and the pane falls back to
nothing silently wrong. Restrictions on the project's files, documents, tables
or pipelines, and records that have since been opened, do not refuse it.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status

from backend.api.deps import get_session
from backend.api.network import basemap as basemap_api
from backend.api.network import entities as network_entities_api
from backend.api.network import entity_brief as entity_brief_api
from backend.api.network import entity_search as entity_search_api
from backend.api.network import entity_timeseries as network_timeseries_api
from backend.api.network import geo as geo_api
from backend.api.network import geo_alerts as geo_alerts_api
from backend.api.network import geo_object_state_history as geo_state_history_api
from backend.api.network import geo_object_states as geo_object_states_api
from backend.api.network import geo_overlays as geo_overlays_api
from backend.api.network import geo_raster_overlays as geo_raster_overlays_api
from backend.api.network import geo_tracks as geo_tracks_api
from backend.api.network import graph as graph_api
from backend.api.network import graph_admin as graph_admin_api
from backend.api.network import graph_artifact_requests as artifact_requests_api
from backend.api.network import graph_binary_route as graph_binary_api
from backend.api.network import site_model_beliefs as site_model_beliefs_api
from backend.api.network import site_model_coverage as site_model_coverage_api
from backend.api.network import site_model_spatial as site_model_spatial_api
from backend.api.network import site_models as site_models_api
from backend.api.network import tiles3d as tiles3d_api
from backend.api.network.layer_scope import network_layer_scope
from backend.api.public_apps.reads import PUBLIC_APP_PREFIX, PublicRead, register_reads
from backend.api.public_apps.scope import NO_STORE_HEADERS, PublicAppRequest
from backend.api.public_apps.type_limits import UNCONFINED, TypeRule
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.network.projections.gated_counts import project_has_record_access

#: The refusal code of a packed artifact public release would have to redact.
PUBLIC_GRAPH_RESTRICTED = "public_graph_restricted"


def public_graph_release(app: PublicAppRequest, call: Mapping[str, Any], project: UUID) -> None:
    """Refuse a packed artifact when the graph of the project being read is restricted.

    ``project`` is the one the read resolved to, which may be a source project
    whose records are restricted though the app's own are not.
    """

    del call
    # The probe answers false for a project outside the stamped tenant, so it is
    # asked under the publication's own tenant.
    with tenant_scope(app.scope.tenant_id), get_session() as session:
        restricted = project_has_record_access(session, project)
    if restricted:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": PUBLIC_GRAPH_RESTRICTED,
                "message": (
                    "This project restricts what a public app may show, so its packed "
                    "graph is not available here. Use the entity reads instead."
                ),
            },
            headers=NO_STORE_HEADERS,
        )


_LAYERED = [Depends(network_layer_scope)]

#: Reads under the network graph router, which apply its graph-layer scope.
PUBLIC_GRAPH_READS: tuple[PublicRead, ...] = (
    PublicRead("/network/graph", graph_api.router, graph_api.get_graph, "public_app_network_graph"),
    PublicRead(
        "/network/shortest-path",
        graph_api.router,
        graph_api.get_shortest_path,
        "public_app_network_shortest_path",
    ),
    PublicRead(
        "/network/graph/binary",
        graph_binary_api.router,
        graph_binary_api.get_graph_binary,
        "public_app_network_graph_binary",
        guard=public_graph_release,
    ),
    PublicRead(
        "/network/graph/binary/artifact-requests/{request_id}",
        artifact_requests_api.router,
        artifact_requests_api.get_graph_artifact_request,
        "public_app_network_graph_artifact_request",
    ),
    PublicRead(
        "/network/graph/binary/artifact-requests/{request_id}/cancel",
        artifact_requests_api.router,
        artifact_requests_api.cancel_graph_artifact_request,
        "public_app_network_cancel_analysis",
        method="POST",
    ),
    PublicRead(
        "/network/color-properties",
        graph_admin_api.router,
        graph_admin_api.get_graph_color_properties,
        "public_app_network_color_properties",
    ),
    PublicRead(
        "/network/geo/alerts",
        geo_alerts_api.router,
        geo_alerts_api.get_geo_alerts,
        "public_app_geo_alerts",
    ),
    PublicRead(
        "/network/geo/regions/{kind}",
        geo_api.router,
        geo_api.get_geo_region_boundaries,
        "public_app_geo_regions",
    ),
    PublicRead(
        "/network/geo/placement-report",
        geo_api.router,
        geo_api.get_geo_placement_report,
        "public_app_geo_placement_report",
    ),
    PublicRead(
        "/network/geo/region-select",
        geo_api.router,
        geo_api.post_geo_region_select,
        "public_app_geo_region_select",
        body="body",
        pin_body_project=True,
    ),
    PublicRead(
        "/network/geo/structures",
        geo_api.router,
        geo_api.post_geo_structures,
        "public_app_geo_structures",
        body="body",
        pin_body_project=True,
    ),
    PublicRead(
        "/network/geo/shape-types",
        geo_api.router,
        geo_api.get_geo_shape_types,
        "public_app_geo_shape_types",
    ),
    PublicRead(
        "/network/geo/tracks",
        geo_tracks_api.router,
        geo_tracks_api.post_geo_tracks,
        "public_app_geo_tracks",
        body="body",
        pin_body_project=True,
    ),
    PublicRead(
        "/network/geo/object-states",
        geo_object_states_api.router,
        geo_object_states_api.post_geo_object_states,
        "public_app_geo_object_states",
        body="body",
        pin_body_project=True,
    ),
    PublicRead(
        "/network/geo/object-state-history",
        geo_state_history_api.router,
        geo_state_history_api.post_geo_object_state_history,
        "public_app_geo_object_state_history",
        body="body",
        pin_body_project=True,
    ),
    PublicRead(
        "/network/basemap/{project_id}/styles",
        basemap_api.router,
        basemap_api.list_basemap_styles,
        "public_app_basemap_styles",
        types=UNCONFINED,
    ),
    PublicRead(
        "/network/basemap/{project_id}/{style}/config",
        basemap_api.router,
        basemap_api.get_basemap_config,
        "public_app_basemap_config",
        types=UNCONFINED,
    ),
    PublicRead(
        "/network/basemap/{project_id}/{style}/{source}/{z}/{x}/{y}.png",
        basemap_api.router,
        basemap_api.get_basemap_tile,
        "public_app_basemap_tile",
        types=UNCONFINED,
    ),
    PublicRead(
        "/network/basemap/{project_id}/{style}/{source}/{z}/{x}/{y}.pbf",
        basemap_api.router,
        basemap_api.get_basemap_vector_tile,
        "public_app_basemap_vector_tile",
        types=UNCONFINED,
    ),
    PublicRead(
        "/network/basemap/{project_id}/{style}/{source}/style/{path:path}",
        basemap_api.router,
        basemap_api.get_basemap_style_document,
        "public_app_basemap_style_document",
        types=UNCONFINED,
    ),
    PublicRead(
        "/network/basemap/{project_id}/{style}/{source}/tilejson/{path:path}",
        basemap_api.router,
        basemap_api.get_basemap_tilejson,
        "public_app_basemap_tilejson",
        types=UNCONFINED,
    ),
    PublicRead(
        "/network/basemap/{project_id}/{style}/{source}/tiles/{path:path}",
        basemap_api.router,
        basemap_api.get_basemap_style_tile,
        "public_app_basemap_style_tile",
        types=UNCONFINED,
    ),
    PublicRead(
        "/network/basemap/{project_id}/{style}/{source}/glyphs/{path:path}",
        basemap_api.router,
        basemap_api.get_basemap_glyph_range,
        "public_app_basemap_glyphs",
        types=UNCONFINED,
    ),
    PublicRead(
        "/network/basemap/{project_id}/{style}/{source}/sprite/{path:path}",
        basemap_api.router,
        basemap_api.get_basemap_sprite,
        "public_app_basemap_sprite",
        types=UNCONFINED,
    ),
    PublicRead(
        "/network/geo/overlays/{project_id}",
        geo_overlays_api.router,
        geo_overlays_api.list_geo_overlays,
        "public_app_geo_overlays",
    ),
    PublicRead(
        "/network/geo/overlays/{project_id}/{overlay_id}/{token}/{z}/{x}/{y}.png",
        geo_overlays_api.router,
        geo_overlays_api.get_geo_overlay_tile,
        "public_app_geo_overlay_tile",
        # ``{token}`` is the publication's link in the public prefix.
        rename={"token": "overlay_token"},
    ),
    PublicRead(
        "/network/geo/overlays/{project_id}/{overlay_id}/image/{version}.png",
        geo_raster_overlays_api.router,
        geo_raster_overlays_api.get_geo_raster_overlay_image,
        "public_app_geo_raster_overlay_image",
    ),
    PublicRead(
        "/network/tiles3d/{project_id}/{set_id}/config",
        tiles3d_api.router,
        tiles3d_api.get_tiles3d_config,
        "public_app_tiles3d_config",
    ),
    PublicRead(
        "/network/tiles3d/{project_id}/{set_id}/{source}/tileset/{path:path}",
        tiles3d_api.router,
        tiles3d_api.get_tiles3d_tileset,
        "public_app_tiles3d_tileset",
    ),
    PublicRead(
        "/network/tiles3d/{project_id}/{set_id}/{source}/content/{path:path}",
        tiles3d_api.router,
        tiles3d_api.get_tiles3d_content,
        "public_app_tiles3d_content",
    ),
    PublicRead(
        "/network/tiles3d/{project_id}/{set_id}/{source}/entity/{key:path}",
        tiles3d_api.router,
        tiles3d_api.resolve_tiles3d_entity,
        "public_app_tiles3d_entity",
    ),
    PublicRead(
        "/network/site-models/{project_id}",
        site_models_api.router,
        site_models_api.list_site_models,
        "public_app_site_models",
    ),
    PublicRead(
        "/network/site-models/{project_id}/{model_id}/assets/{path:path}",
        site_models_api.router,
        site_models_api.read_site_model_asset,
        "public_app_site_model_asset",
    ),
    PublicRead(
        "/network/site-models/{project_id}/{model_id}/entity-geometries/{geometry_id}/content",
        site_model_spatial_api.router,
        site_model_spatial_api.read_site_model_entity_geometry,
        "public_app_site_model_entity_geometry",
    ),
    PublicRead(
        "/network/site-models/{model_id}/placements",
        site_model_spatial_api.router,
        site_model_spatial_api.list_site_model_entity_placements,
        "public_app_site_model_placements",
    ),
    PublicRead(
        "/network/spatial-world-snapshots/{snapshot_id}/placements",
        site_model_spatial_api.router,
        site_model_spatial_api.list_spatial_world_snapshot_placements,
        "public_app_spatial_snapshot_placements",
    ),
    PublicRead(
        "/network/site-models/{model_id}/entities/{entity_id}/spatial-belief",
        site_model_beliefs_api.router,
        site_model_beliefs_api.get_site_model_entity_spatial_belief,
        "public_app_site_model_spatial_belief",
    ),
    PublicRead(
        "/network/site-models/{model_id}/coverage-projection",
        site_model_coverage_api.router,
        site_model_coverage_api.get_site_model_coverage_projection,
        "public_app_site_model_coverage_projection",
    ),
    PublicRead(
        "/network/site-models/{model_id}/coverage-rays",
        site_model_coverage_api.router,
        site_model_coverage_api.list_site_model_coverage_rays,
        "public_app_site_model_coverage_rays",
    ),
)

#: Entity reads of the network surface, which have no graph layer.
PUBLIC_ENTITY_READS: tuple[PublicRead, ...] = (
    PublicRead(
        "/network/search",
        entity_search_api.router,
        entity_search_api.search_entities,
        "public_app_network_search",
        types=TypeRule(types=("entity_type",), fill="entity_type"),
    ),
    PublicRead(
        "/network/property-facets",
        network_entities_api.router,
        network_entities_api.get_facets,
        "public_app_network_property_facets",
    ),
    PublicRead(
        "/network/entity-scores",
        entity_brief_api.router,
        entity_brief_api.list_entity_scores,
        "public_app_entity_scores",
    ),
    PublicRead(
        "/network/entity/{entity_id}",
        network_entities_api.router,
        network_entities_api.get_entity_detail,
        "public_app_network_entity",
        # Profiles include claim evidence, source identifiers and projection
        # metadata; the redacted display fields already exist at the top level.
        omit=("source_documents", "profile", "proposal_counts"),
    ),
    PublicRead(
        "/network/entity/{entity_id}/brief",
        entity_brief_api.router,
        entity_brief_api.get_entity_brief,
        "public_app_entity_brief",
    ),
    PublicRead(
        "/network/entity/{entity_id}/timeseries-snapshot",
        network_timeseries_api.router,
        network_timeseries_api.get_entity_timeseries_snapshot,
        "public_app_entity_timeseries_snapshot",
        types=TypeRule(ids=("entity_id",)),
    ),
    PublicRead(
        "/network/neighbors/{entity_id}",
        network_entities_api.router,
        network_entities_api.get_neighbors,
        "public_app_network_neighbors",
    ),
)

PUBLIC_NETWORK_READS: tuple[PublicRead, ...] = PUBLIC_GRAPH_READS + PUBLIC_ENTITY_READS

router = APIRouter(prefix=PUBLIC_APP_PREFIX, tags=["public-apps"])
register_reads(router, PUBLIC_GRAPH_READS, dependencies=_LAYERED)
register_reads(router, PUBLIC_ENTITY_READS)

__all__ = [
    "PUBLIC_GRAPH_RESTRICTED",
    "PUBLIC_NETWORK_READS",
    "public_graph_release",
    "router",
]
