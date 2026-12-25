"""Geographic reads over the network projection: windows, regions, and clips.

Four surfaces live here and they are four different execution paths, not four
parameterizations of one.

``_build_geo_graph_response`` serves the geographic pane's JSON window. It is
separate from ``graph_build._build_graph_response`` because the geographic
window is node-first (see ``windows/loader_geo``) and reports a placement
freshness block and an in-view placed count the relational window has no
concept of.

``region-select`` answers "which ENTITIES are inside this drawn ring". Entity
position lives in ``entity_geo_positions``, so this is an indexed Postgres
envelope probe followed by an exact shapely refine over a capped candidate
set. Both stages live in ``modules/ontology/geo/containment``, shared with the
geofence sweep: a saved fence and the lasso an operator draws to check it must
never disagree about a truck sitting on the boundary line.

``geofences`` promotes a drawn ring into an ontology object, so rules can fire
on it. The ephemeral lasso above stays exactly as it is -- a throwaway ring is
still the fastest way to ask a question, and promotion is explicit and named.

``spatial-clip`` answers "which ROWS of this DataTable are inside this drawn
ring" and writes them back as a DataTable. It is the clip action on the
region panel (``geo/region/SpatialClipForm``); the geometry lives in a
GEOMETRY column, so it is DuckDB's question, and it degrades visibly.

``geo_tracks`` separately answers "where did these named assets go over this
window". It is separated because temporal playback extends that named-entity
contract rather than any of the caller-selected-shape paths in this module.

Drawn regions never reach the graph routes as a query parameter. A ring with
more than a few hundred vertices does not survive a query string (see
``geo/polygon.py``), and a polygon applied after a top-N window would bias the
sample rather than filter it. Regions go through ``region-select``, which
returns ids.

The first three are selected by a caller-supplied shape, and that is what makes
record access load-bearing here rather than cosmetic. Withholding a coordinate
is not enough when the caller chose the box: anything they can observe that
varies with the shape -- a node still present in the payload, an edge to
nowhere, an "of M in view" count, a candidate count -- is one bit about where
the facility is, and a shape can be redrawn as tightly as they like. So every
figure and every row a response carries describes ONE population, the one the
caller may read. Every read here runs on the caller's governed session, so
row-level security removes hidden entities, placements and projection rows
before the shape is evaluated. A public read (a published app) also requires
``embed``: candidates are filtered through ``public_embed`` before anything is
counted.

Branch scope is handled explicitly here rather than by the ORM listener.
``entity_geo_positions`` is in ``EXACT_BRANCH_SCOPE_TABLES``, so an ORM select
inside a branch sees only that branch's rows -- and a branch projection is
built from MAIN entities, whose placements carry no branch id. Read through
the ORM, every facility would vanish from the map the moment anyone opened a
branch. These queries are raw SQL carrying the same overlay
``core/network/projections/geo_placement`` uses, so the read model and the
placement gate agree about what is visible.

"""

from __future__ import annotations

import logging
import uuid
from typing import Any, Optional, Sequence

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    verify_project_capability,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.api.network.geo_placement_totals import (
    visible_geo_placement_counts,
)
from backend.api.network.geo_tracks import router as geo_tracks_router
from backend.api.network.projection_state import (
    _blocked_graph_response,
    _enqueue_projection_recompute,
    _network_projection_meta,
    _projection_status,
)
from backend.core.auth.base import AuthUser
from backend.core.network.projections.contracts import ProjectedGraphWindow
from backend.core.network.projections.gated_counts import (
    gated_projection_counts,
    project_has_record_access,
)
from backend.core.network.projections.geo_placement import (
    geo_placement_is_current,
    refresh_geo_placement_for_read,
)
from backend.core.network.projections.geo_sql import bound_types_select
from backend.core.network.projections.windows.loader import (
    SPACE_LNGLAT,
    load_projected_graph_tile,
    load_projected_graph_window,
    projection_window_meta,
)
from backend.core.network.projections.windows.loader_filters import _entity_property_clauses
from backend.core.network.projections.windows.ranking import (
    GEO_IN_BBOX_COUNT_CAP,
    projected_spatial_node_count,
)
from backend.core.ontology.branch_scope import (
    branch_overlay_predicate_sql,
    branch_resource_overlay_predicate_sql,
    branch_scope_sql_params,
)
from backend.core.tables.duckdb.spatial import (
    MAX_SPATIAL_CLIP_ROWS,
    SpatialColumnError,
    build_spatial_predicate,
    geometry_column_name,
    has_geometry_bounds_columns,
    refine_wkt_rows,
    spatial_available,
)
from backend.core.tables.ingestion.branching import visible_table_or_none
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.geo.bindings import geo_bindings_for_project
from backend.modules.ontology.geo.containment import (
    BOUND_TYPE_JOIN,
    GEO_REGION_CANDIDATE_CAP,
    bound_types_cte_sql,
    placement_scope_sql,
    refine_candidates,
    region_candidates,
)
from backend.modules.ontology.geo.geofences import (
    GEOFENCE_ENTITY_TYPE,
    GEOFENCE_ZONE_KINDS,
    GeofenceError,
    create_geofence,
)
from backend.modules.ontology.geo.polygon import (
    GEO_MAX_RING_VERTICES,
    DecodedPolygon,
    PolygonError,
    PolygonSupportUnavailableError,
    decode_request_polygon,
)
from backend.modules.ontology.geo.region_geometry import (
    REGION_BOUNDARY_DIR,
    REGION_BOUNDARY_FILES,
    RegionGeometryError,
    attach_region_geometry,
)
from backend.modules.ontology.geo.structures import structure_facts, structure_payload
from backend.modules.ontology.geo.zones import drawable_zone_types
from backend.modules.ontology.property_filters import (
    PropertyFilter,
    build_property_filter_clause,
    parse_property_filters,
)
from backend.modules.ontology.property_values.service import (
    property_definitions_for_project,
)
from backend.modules.permissions.data_access.public_embed import public_embed_hidden
from backend.modules.permissions.data_access.record_admission import required_operations
from backend.modules.permissions.disclosure import is_public_disclosure

logger = logging.getLogger(__name__)

router = APIRouter()
router.include_router(geo_tracks_router)

# How many entity ids one region select may return. Bounds the response, not
# the question -- the candidate count and the truncation flag travel back
# either way.
GEO_REGION_RESULT_CAP = 100_000

# Batch size for the property-filter intersection. An IN list of a hundred
# thousand ids is a planner problem, not a correctness one, so it is chunked.
_PROPERTY_FILTER_CHUNK = 5_000


def _placement_rows_sql() -> str:
    """Every visible placement row of the project: id, status and reason.

    Same base-table overlay as the region probe, for the same reason: as a
    ``DISTINCT ON`` CTE the group-by ran above a sort of every placement row in
    the project.

    One table, no join. The entity's CURRENT type comes from
    :func:`_placed_entity_types_sql`, read off ``entities`` rather than a
    denormalized copy so reclassification cannot leave the report describing a
    type the entity no longer has, and the two are matched in Python. As one
    SQL join the plan rested on the row estimates, and a project loaded since
    the last ANALYZE estimates one row on each side: the nested loop that
    follows rereads one table per row of the other (see
    ``containment.region_candidates``)."""

    return f"""
    SELECT placement.entity_id AS entity_id,
           placement.placement_status AS placement_status,
           placement.placement_reason AS placement_reason
      FROM entity_geo_positions placement
     WHERE {placement_scope_sql("placement")}
"""


def _visible_bound_entities_sql() -> str:
    """FROM/WHERE of the entities the placement report may count: bound to the
    map in the reader's view, live, not refused, and visible on this branch.
    Shared by the type counts and the status counts, so the two cannot
    disagree about which entities count."""

    return f"""
      FROM entities entity{BOUND_TYPE_JOIN}
     WHERE entity.project_id = :project_id
       AND entity.archived_at IS NULL
       AND NOT (entity.id = ANY(CAST(:refused_entity_ids AS uuid[])))
       AND {branch_resource_overlay_predicate_sql("entity", resource_kind="entity")}"""


def _placed_entity_types_sql() -> str:
    """The current type of every entity the report may count.

    Same ``bound_types`` join as :func:`_bound_type_entity_counts_sql`. A type
    whose binding is not visible to this reader reports as bound=false with
    zero rows of every status, which is what the map shows; counting its
    surviving Main placement rows would tell an analyst that facilities are
    drawn where none are."""

    return f"""{bound_types_cte_sql()}
    SELECT entity.id AS entity_id, entity.entity_type AS entity_type{_visible_bound_entities_sql()}
"""


def _placement_status_counts(
    session: Session, params: dict[str, Any]
) -> dict[tuple[str, str, str | None], int]:
    """``(entity_type, placement_status, placement_reason)`` -> row count."""

    entity_types = {
        row["entity_id"]: str(row["entity_type"])
        for row in session.execute(text(_placed_entity_types_sql()), params).mappings()
    }
    counts: dict[tuple[str, str, str | None], int] = {}
    for row in session.execute(text(_placement_rows_sql()), params).mappings():
        entity_type = entity_types.get(row["entity_id"])
        if entity_type is None:
            continue
        reason = row["placement_reason"]
        key = (entity_type, str(row["placement_status"]), None if reason is None else str(reason))
        counts[key] = counts.get(key, 0) + 1
    return counts


def _bound_type_entity_counts_sql() -> str:
    """How many entities each bound type actually has.

    The denominator the status counts are missing. A binding saved with
    placement deferred produces no placement rows at all, so without this the
    report cannot tell "nothing placed yet" from "nothing to place" -- and the
    deferred window would be exactly as silent as the empty map the inline
    placement cap exists to prevent.

    Same ``bound_types`` join and same overlay predicates as the status query,
    so the two cannot disagree about which types or which entities count."""

    return f"""{bound_types_cte_sql()}
    SELECT entity.entity_type AS entity_type,
           count(*) AS row_count{_visible_bound_entities_sql()}
     GROUP BY entity.entity_type
"""


def _bound_types_sql() -> str:
    """Every type in the registry with its declared binding, so a bound type
    with zero placement rows reports as "bound, nothing placed" instead of
    being absent from the report entirely -- which is exactly the state a
    broken binding produces.

    The same select :func:`containment.bound_types_cte_sql` joins against, so the report's
    "bound" column and the rows it counts cannot disagree about which types
    are on the map."""

    return bound_types_select(
        branch_predicate=branch_overlay_predicate_sql(
            "definition", table="entity_type_definitions", resource_kind="entity_type"
        )
    )


# ---------------------------------------------------------------------------
# Geographic graph window, served by GET /network/graph?space=lnglat
# ---------------------------------------------------------------------------


def _build_geo_graph_response(
    project_id: uuid.UUID,
    entity_types: list[str] | None,
    relationship_types: list[str] | None,
    min_mention_count: int,
    max_nodes: int,
    max_edges: int,
    caller_capabilities: frozenset[str],
    bbox: tuple[float, float, float, float] | None,
    compact: bool,
    tile: bool,
    property_filters: Sequence[PropertyFilter] | None = None,
) -> dict:
    """Load a geographic graph window. Runs in a thread pool.

    Deliberately carries no ``center_entity_id``/``hops``: a focus expansion
    is a graph-distance question, and answering it in a map pane returns nodes
    with nowhere honest to draw them. ``caller_capabilities`` decides only
    whether the caller may queue a projection recompute.
    """

    with get_session() as session:
        project = session.get(Project, project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="Project not found")
        tenant_id = project.tenant_id
        can_recompute = "ontology.data.write" in caller_capabilities
        projection, projection_status, current_signature = _projection_status(
            session,
            project_id=project_id,
            tenant_id=tenant_id,
            validate_freshness=False,
        )
        if projection is not None:
            # The SAME refresh the geographic binary artifact read performs, and
            # here for the reason that sweep exists to catch: two geographic
            # surfaces that disagree about placement are two surfaces that can
            # be told apart, and a difference between them is a signal about
            # what is on the map. Placement is re-applied only by the
            # materializer otherwise, which is gated on the graph revision, so
            # a moved placement signature reaches neither surface on its own.
            # Cheap in the ordinary case: one indexed aggregate, no lock, and
            # it returns before writing anything when the placement is current.
            # Bounded in the expensive one: above MAX_INLINE_GEO_PLACEMENT_NODES
            # the pass goes to the worker and this read serves one stale render
            # rather than holding the projection lock for seconds.
            refresh_geo_placement_for_read(session, projection=projection)
        if projection is None or projection_status != "fresh":
            execution = (
                _enqueue_projection_recompute(
                    session,
                    project=project,
                    source=f"network_geographic_{projection_status}",
                    reader_poll=True,
                )
                if can_recompute
                else None
            )
            if execution is not None:
                session.commit()
            return _blocked_graph_response(
                session,
                project_id=project_id,
                tenant_id=tenant_id,
                projection=projection,
                status=projection_status,
                current_signature=current_signature,
                can_recompute=can_recompute,
                execution=execution,
                max_nodes=max_nodes,
                max_edges=max_edges,
                center_entity_ids=[],
                hops=1,
            )

        if tile and bbox is not None:
            window = load_projected_graph_tile(
                session,
                projection=projection,
                bbox=bbox,
                max_nodes=max_nodes,
                max_edges=max_edges,
                entity_types=entity_types,
                relationship_types=relationship_types,
                min_mention_count=min_mention_count,
                property_filters=property_filters,
                space=SPACE_LNGLAT,
            )
        else:
            window = load_projected_graph_window(
                session,
                projection=projection,
                max_nodes=max_nodes,
                max_edges=max_edges,
                entity_types=entity_types,
                relationship_types=relationship_types,
                min_mention_count=min_mention_count,
                property_filters=property_filters,
                bbox=bbox,
                compact=compact,
                space=SPACE_LNGLAT,
            )

        window_counts = gated_projection_counts(session, projection)
        meta: dict[str, Any] = {
            # Counted over the records this caller may count.
            "total_entities": window_counts.entities,
            "total_relationships": window_counts.relationships,
            "returned_nodes": len(window.nodes),
            "returned_edges": len(window.edges),
            "communities_detected": window_counts.communities,
            "type_counts": window.type_counts,
            "relationship_type_counts": window.relationship_type_counts,
            "graph_window": projection_window_meta(window),
            "coordinate_space": SPACE_LNGLAT,
            "geo_placement": {
                # Counted like ``total_entities`` above: the project-wide stored
                # ``geo_node_count`` beside a figure over the caller's records
                # would say how many placed facilities are hidden.
                **visible_geo_placement_counts(session, projection),
                "current": geo_placement_is_current(session, projection=projection),
                "signature": projection.geo_placement_signature,
            },
            "graph_projection": _network_projection_meta(
                session,
                project_id=project_id,
                tenant_id=tenant_id,
                projection=projection,
                status=projection_status,
                current_signature=current_signature,
                can_recompute=can_recompute,
            ),
        }
        if bbox is not None:
            # "Showing 5,000 of 41,203 placed facilities in view" is the
            # difference between a sampled map and a wrong one. Only a caller
            # holding the bbox can ask, so the count is computed here rather
            # than inside the window loader.
            #
            # Counted over the population this CALLER may read, not over the
            # box. The two must agree or the readout becomes an oracle:
            # a caller handed ``returned_nodes: 0`` beside
            # ``in_bbox_placed_count: 1`` has been told a facility is in the
            # box, and can shrink the box until the count flips to recover its
            # position without ever being shown a coordinate.
            meta["in_bbox_placed_count"] = projected_spatial_node_count(
                session,
                projection=projection,
                bbox=bbox,
                entity_types={t for t in entity_types or [] if t} or None,
                min_mention_count=min_mention_count,
                # The same property predicates the window itself was selected
                # through. Without them the readout counted a wider population
                # than the payload drew from and "showing 3 of 41,203" was a
                # different question from the one the pane asked.
                property_clauses=_entity_property_clauses(
                    session,
                    projection=projection,
                    property_filters=property_filters,
                ),
                space=SPACE_LNGLAT,
            )
            _assert_window_flag_is_box_scoped(
                window,
                in_bbox_placed_count=meta["in_bbox_placed_count"],
                max_nodes=max_nodes,
            )
        return {"nodes": window.nodes, "edges": window.edges, "meta": meta}


def _assert_window_flag_is_box_scoped(
    window: ProjectedGraphWindow,
    *,
    in_bbox_placed_count: int,
    max_nodes: int,
) -> None:
    """The invariant that makes ``has_more_nodes`` safe, checked rather than
    described.

    In this space the flag means "the box holds more nodes THIS CALLER MAY SEE
    than the budget returned", so it can only be true when the caller's own
    in-view count exceeds the budget. Any flag derived instead from a
    project-wide total -- ``projection.geo_node_count``, ``geo_placement``'s
    ``placed``, or anything computed from them -- breaks this the moment the
    budget is raised above the placed total, which is precisely the request an
    attacker makes: it reports "there is more" while the caller's own count says
    the box is fully drawn, and bisecting the box turns that disagreement into a
    protected facility's coordinate.

    Skipped above :data:`GEO_IN_BBOX_COUNT_CAP`, where the count is deliberately
    "at least the cap" rather than a total and has nothing exact to compare.

    Raises rather than logs. A response that fails this test is a disclosure,
    and a 500 is the correct answer to a disclosure.
    """

    if not window.has_more_nodes or max_nodes >= GEO_IN_BBOX_COUNT_CAP:
        return
    if in_bbox_placed_count <= max_nodes:
        raise ValueError(
            "geographic has_more_nodes is not box-scoped: the caller's in-view count "
            f"({in_bbox_placed_count}) is within the node budget ({max_nodes}), so the "
            "flag was derived from a population the caller cannot see"
        )


# ---------------------------------------------------------------------------
# Placement report
# ---------------------------------------------------------------------------


@router.get("/geo/regions/{kind}")
def get_geo_region_boundaries(
    kind: str,
    user: AuthUser = Depends(get_current_user),
) -> FileResponse:
    """Serve the public-domain boundary set the regions map mode fills.

    Natural Earth countries or states (see ``backend/data/geo/README.md``),
    bundled with the API rather than the frontend so an embedded app, whose
    frame may only reach this API, can draw the mode too. The file is the same
    for every project and tenant: no project data is read, so the only proof
    is that the caller is a Lodge user. Immutable per deployment, hence the
    long cache.
    """

    _ = user
    filename = REGION_BOUNDARY_FILES.get(kind)
    if filename is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="unknown region boundary set",
        )
    return FileResponse(
        REGION_BOUNDARY_DIR / filename,
        media_type="application/geo+json",
        headers={"Cache-Control": "public, max-age=86400, immutable"},
    )


class GeoRegionAttachRequest(BaseModel):
    """Copy a bundled boundary set's polygons onto the entities that stand
    for them (see ``region_geometry.attach_region_geometry``)."""

    project_id: uuid.UUID
    entity_type: str = Field(min_length=1, max_length=64)
    match_by: str = Field(default="name", pattern="^(name|code)$")
    code_property: Optional[str] = Field(default=None, max_length=128)
    geometry_property: str = Field(default="geometry", min_length=1, max_length=128)
    dry_run: bool = False


@router.post("/geo/regions/{kind}/attach")
def post_geo_region_attach(
    kind: str,
    body: GeoRegionAttachRequest,
    user: AuthUser = Depends(get_current_user),
) -> dict:
    """Give a type's entities the region polygons the map already draws.

    A schema write: the type gains a geometry property and a geojson binding
    when it has neither, so the proof is the one the type editor requires,
    plus project access. ``dry_run`` answers the matching report without
    touching anything, which is how an operator checks names before the
    polygons land.
    """

    if kind not in REGION_BOUNDARY_FILES:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="unknown region boundary set",
        )
    with get_session() as session:
        verify_project_capability(session, body.project_id, user, "ontology.schema.write")
        project = session.get(Project, body.project_id)
        if project is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
        try:
            report = attach_region_geometry(
                session,
                project=project,
                kind=kind,
                entity_type=body.entity_type,
                match_by=body.match_by,
                code_property=body.code_property,
                geometry_property=body.geometry_property,
                dry_run=body.dry_run,
                actor_id=uuid.UUID(str(user.user_id)),
            )
        except RegionGeometryError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
            ) from exc
        session.commit()
    return report.as_dict()


@router.get("/geo/placement-report")
def get_geo_placement_report(
    project_id: uuid.UUID = Query(...),
    user: AuthUser = Depends(get_current_user),
) -> dict:
    """Per-type placement outcomes for the project's geographic bindings.

    The surface that answers "why is this facility not on the map". An entity
    of a geo-bound type normally has a placement row, so one that could not be
    placed appears here with the reason rather than silently not rendering.

    The exception is a binding saved with placement deferred, which writes no
    placement rows until the caller finishes the resumable pass. That state is
    why each type carries ``entities`` alongside its status counts: entities
    above zero with every status at zero is a pass that has not finished, and
    it is the only thing that produces that shape.

    Declared ``def``, not ``async def``: the body is two aggregate queries over
    every placement row in the project and nothing awaits. FastAPI runs a sync
    endpoint in its threadpool, which is where that work belongs; as a
    coroutine it would hold the event loop for the whole scan.
    """

    with get_session() as session:
        verify_project_capability(session, project_id, user, "ontology.data.read")
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )
        project = session.get(Project, project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="Project not found")
        return _placement_report(session, project=project)


# The project's readable entities the ``aggregate`` operation (and ``embed`` on
# a public read) refuses. The candidate list is built inside the statement, so
# no project-sized identifier list crosses into Python.
_AGGREGATE_REFUSED_ENTITIES_SQL = text(
    "SELECT d.target_id FROM lodge_denied_access_operations(:project_id, 'entity', "
    "ARRAY(SELECT id FROM entities WHERE project_id = :project_id AND archived_at IS NULL), "
    ":operation) d WHERE d.property_name = ''"
)


def _aggregate_refused_entity_ids(session: Session, project: Project) -> list[uuid.UUID]:
    """Readable entities a count over ``project`` must leave out.

    Nothing is asked when the project's graph is unrestricted.
    """
    if not project_has_record_access(session, project.id):
        return []
    refused: set[uuid.UUID] = set()
    for operation in required_operations("aggregate"):
        refused.update(
            session.execute(
                _AGGREGATE_REFUSED_ENTITIES_SQL,
                {"project_id": project.id, "operation": operation},
            ).scalars()
        )
    return sorted(refused)


def _placement_report(session: Session, *, project: Project) -> dict:
    """Placement counts over the entities this caller may count."""
    params: dict[str, Any] = {
        "project_id": project.id,
        "tenant_id": project.tenant_id,
        "refused_entity_ids": _aggregate_refused_entity_ids(session, project),
        **branch_scope_sql_params(),
    }
    by_type: dict[str, dict[str, Any]] = {}

    for row in session.execute(text(_bound_types_sql()), params).mappings():
        binding = row["geo_binding"] or {}
        by_type[str(row["name"])] = {
            "bound": bool(binding),
            "binding_kind": binding.get("kind"),
            # The type's entity count, not a sum of placement rows. Without it,
            # a bound type whose placement was deferred and never finished
            # reports all-zero -- indistinguishable from a bound type that
            # simply has no entities. That would make an abandoned deferred
            # pass invisible in the one report built to explain an empty map.
            # ``entities`` above zero with every status at zero is exactly that
            # state and nothing else produces it.
            "entities": 0,
            "placed": 0,
            "out_of_range": 0,
            "unparsed": 0,
            "missing": 0,
            "reasons": {},
        }

    for row in session.execute(text(_bound_type_entity_counts_sql()), params).mappings():
        # Same direct-lookup reasoning as the status counts below: this query
        # joins the same ``bound_types`` select, so a counted type is a key.
        by_type[str(row["entity_type"])]["entities"] = int(row["row_count"])

    for (entity_type, placement_status, reason), count in _placement_status_counts(
        session, params
    ).items():
        # A direct lookup: counted types come from the same ``bound_types``
        # select the loop above enumerated, so each is already a key.
        entry = by_type[entity_type]
        entry[placement_status] = entry.get(placement_status, 0) + count
        if reason is not None:
            entry["reasons"][reason] = entry["reasons"].get(reason, 0) + count

    totals = {
        "entities": sum(entry["entities"] for entry in by_type.values()),
        "placed": sum(entry["placed"] for entry in by_type.values()),
        "out_of_range": sum(entry["out_of_range"] for entry in by_type.values()),
        "unparsed": sum(entry["unparsed"] for entry in by_type.values()),
        "missing": sum(entry["missing"] for entry in by_type.values()),
        "bound_types": sum(1 for entry in by_type.values() if entry["bound"]),
    }
    totals["unplaceable"] = totals["out_of_range"] + totals["unparsed"] + totals["missing"]
    return {"by_type": by_type, "totals": totals}


# ---------------------------------------------------------------------------
# Region select
# ---------------------------------------------------------------------------


class RegionSelectRequest(BaseModel):
    """A drawn region plus the same filters the pane already carries."""

    project_id: uuid.UUID
    polygon: dict[str, Any] = Field(
        description="GeoJSON Polygon or MultiPolygon. Repaired and oriented server-side.",
    )
    entity_types: Optional[list[str]] = None
    min_mention_count: int = Field(default=1, ge=1)
    prop: list[str] = Field(
        default_factory=list,
        description="Typed property filters, same grammar as the graph routes.",
    )


@router.post("/geo/region-select")
def post_geo_region_select(
    body: RegionSelectRequest,
    user: AuthUser = Depends(get_current_user),
) -> dict:
    """Return the entities whose placement falls inside a drawn region.

    Two stages. An indexed envelope overlap in Postgres produces a capped
    candidate set, then shapely decides each candidate exactly. The exact test
    is ``intersects``, never ``within``: a footprint straddling the boundary
    is part of the region an analyst drew around it, and a point exactly on
    the boundary counts as inside.

    Declared ``def``, not ``async def``. The shapely refine is a CPU pass over
    up to the candidate cap, measured in whole seconds on a drawn region of any
    size, and there is nothing to await; on the event loop it would stall every
    other request in the worker while one analyst finished a lasso.
    """

    polygon = _decoded_polygon(body.polygon)
    try:
        property_filters = parse_property_filters(body.prop)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc

    with get_session() as session:
        verify_project_capability(session, body.project_id, user, "ontology.data.read")
        verify_project_export_controls(
            session,
            body.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
        )
        project = session.get(Project, body.project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="Project not found")

        entity_types = [t for t in body.entity_types or [] if t]
        params: dict[str, Any] = {
            "project_id": project.id,
            "tenant_id": project.tenant_id,
            "min_mention_count": body.min_mention_count,
            "min_lon": polygon.bounds[0],
            "min_lat": polygon.bounds[1],
            "max_lon": polygon.bounds[2],
            "max_lat": polygon.bounds[3],
            "candidate_limit": GEO_REGION_CANDIDATE_CAP + 1,
            **branch_scope_sql_params(),
        }
        if entity_types:
            params["entity_types"] = entity_types
        # The candidate set is the caller's own, before the shape is evaluated.
        # Every figure this route returns -- ``count``, ``by_type``,
        # ``candidate_count``, ``truncated`` -- is derived from this one list,
        # so a number that described the region rather than the caller's view
        # of it would say a facility is inside the drawn ring without naming
        # it, and a ring can be redrawn as tightly as the analyst likes.
        candidates = _public_candidates(
            session,
            project,
            region_candidates(
                session, params, entity_type_filter=bool(entity_types), operation="read"
            ),
        )
        candidate_truncated = len(candidates) > GEO_REGION_CANDIDATE_CAP
        if candidate_truncated:
            candidates = candidates[:GEO_REGION_CANDIDATE_CAP]

        matched = refine_candidates(candidates, polygon)
        if property_filters:
            matched = _apply_property_filters(
                session,
                project=project,
                matched=matched,
                property_filters=property_filters,
            )

        result_truncated = len(matched) > GEO_REGION_RESULT_CAP
        if result_truncated:
            matched = matched[:GEO_REGION_RESULT_CAP]

        by_type: dict[str, int] = {}
        for _entity_id, entity_type in matched:
            by_type[entity_type] = by_type.get(entity_type, 0) + 1

        return {
            "entity_ids": [str(entity_id) for entity_id, _ in matched],
            "count": len(matched),
            "by_type": by_type,
            "candidate_count": len(candidates),
            "candidate_cap": GEO_REGION_CANDIDATE_CAP,
            "result_cap": GEO_REGION_RESULT_CAP,
            "truncated": candidate_truncated or result_truncated,
            "polygon_repaired": polygon.repaired,
        }


def _structure_page(
    session: Session,
    project: Project,
    params: dict[str, Any],
    after: uuid.UUID | None,
    limit: int,
    *,
    entity_type_filter: bool,
) -> tuple[list[Any], bool]:
    """One page of shape candidates the caller may see, and whether more follow.

    "More" is decided on the candidate rows, before the public filter: a page
    the filter thinned still has rows after it. A page the filter emptied
    entirely is read past here rather than answered, because the only cursor
    it could offer is the id of a row the caller was not shown.
    """
    cursor = after
    while True:
        candidates = region_candidates(
            session,
            {**params, "after_entity_id": cursor},
            entity_type_filter=entity_type_filter,
            operation="read",
            geometry_only=True,
        )
        more = len(candidates) > limit
        candidates = candidates[:limit]
        shaped = _public_candidates(session, project, candidates)
        if shaped or not more:
            return shaped, more
        cursor = candidates[-1]["entity_id"]


def _public_candidates(session: Session, project: Project, rows: list[Any]) -> list[Any]:
    """``rows`` without the entities a public read must leave out.

    A signed-in read, or a project whose graph is unrestricted, asks nothing.
    """
    if not rows or not is_public_disclosure():
        return rows
    if not project_has_record_access(session, project.id):
        return rows
    hidden = public_embed_hidden(
        session, project.id, AssetKind.ENTITY, [row["entity_id"] for row in rows]
    )
    return [row for row in rows if row["entity_id"] not in hidden]


def _apply_property_filters(
    session: Session,
    *,
    project: Project,
    matched: list[tuple[uuid.UUID, str]],
    property_filters: Sequence[PropertyFilter],
) -> list[tuple[uuid.UUID, str]]:
    """Intersect the in-region set with the pane's typed property filters.

    Runs AFTER the geometry refine, on the smaller set, and in chunks: the
    filters are correlated EXISTS clauses over ``ontology_property_values``
    and feeding them a hundred-thousand-element IN list is a planner problem.
    """

    if not matched:
        return matched
    definitions_by_name = property_definitions_for_project(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
    )
    try:
        clauses = build_property_filter_clause(
            property_filters,
            target="entity",
            project_id=project.id,
            tenant_id=project.tenant_id,
            definitions_by_name=definitions_by_name,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc

    kept: set[uuid.UUID] = set()
    ids = [entity_id for entity_id, _ in matched]
    for start in range(0, len(ids), _PROPERTY_FILTER_CHUNK):
        chunk = ids[start : start + _PROPERTY_FILTER_CHUNK]
        statement = select(Entity.id).where(col(Entity.id).in_(chunk))
        for clause in clauses:
            statement = statement.where(clause)
        kept.update(session.exec(statement).all())
    return [(entity_id, entity_type) for entity_id, entity_type in matched if entity_id in kept]


# ---------------------------------------------------------------------------
# Geofences
# ---------------------------------------------------------------------------


class GeofenceCreateRequest(BaseModel):
    """Promote a drawn ring into a named zone object.

    ``boundary`` goes through :func:`_decoded_polygon`, which is
    ``decode_request_polygon`` -- the same 20k-vertex, 256 KB and depth-8
    bounds, the same ``make_valid`` repair and the same winding fix
    region-select and spatial-clip get. There is deliberately no second
    decoder: a fence that accepted a ring region-select refuses is a fence
    whose alerts an operator cannot reproduce by drawing the same shape.
    """

    project_id: uuid.UUID
    name: str = Field(min_length=1, max_length=512)
    boundary: dict[str, Any] = Field(
        description="GeoJSON Polygon or MultiPolygon. Repaired and oriented server-side.",
    )
    zone_kind: str = Field(description=f"One of {', '.join(GEOFENCE_ZONE_KINDS)}.")
    notes: Optional[str] = Field(default=None, max_length=4096)


@router.post("/geo/geofences")
def post_geo_geofences(
    body: GeofenceCreateRequest,
    user: AuthUser = Depends(get_current_user),
) -> dict:
    """Create a geofence: an entity, its placement, and its state, atomically.

    ``ontology.data.write`` and the write-side compliance gates, the same
    ladder ``spatial-clip`` carries, because this creates a durable project
    object that rules will act on -- not because it draws a shape. Reading the
    map lets you draw all the lassoes you like; minting an object other people's
    automation fires on takes write authority.

    Declared ``def``, not ``async def``: the body decodes a polygon with
    shapely, writes an entity, resolves its placement and emits a domain event,
    and awaits nothing. FastAPI's threadpool is where that belongs.
    """

    polygon = _decoded_polygon(body.boundary)

    with get_session() as session:
        verify_project_capability(session, body.project_id, user, "ontology.data.write")
        # A geofence is a new ontology object, so it carries the same IRB gate
        # every other object-creating path does. Without it a project whose
        # protocol has lapsed refuses every upload while still accepting new
        # graph objects through the map.
        verify_project_irb_active(
            session,
            body.project_id,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        verify_project_export_controls(
            session,
            body.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        project = session.get(Project, body.project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="Project not found")

        try:
            entity = create_geofence(
                session,
                project_id=project.id,
                tenant_id=project.tenant_id,
                name=body.name,
                polygon=polygon,
                zone_kind=body.zone_kind,
                notes=body.notes,
                actor_id=getattr(user, "id", None),
            )
        except GeofenceError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc
        session.commit()
        session.refresh(entity)
        return {
            "geofence_id": str(entity.id),
            "name": entity.canonical_name,
            "entity_type": GEOFENCE_ENTITY_TYPE,
            "zone_kind": body.zone_kind,
            "vertex_count": polygon.vertex_count,
            "polygon_repaired": polygon.repaired,
        }


# ---------------------------------------------------------------------------
# Spatial clip
# ---------------------------------------------------------------------------


class SpatialClipRequest(BaseModel):
    """Clip a DataTable's GEOMETRY column to a drawn region into a new table."""

    project_id: uuid.UUID
    datatable_id: uuid.UUID
    polygon: dict[str, Any]
    target_table_name: str = Field(min_length=1, max_length=512)


@router.post("/geo/spatial-clip")
def post_geo_spatial_clip(
    body: SpatialClipRequest,
    user: AuthUser = Depends(get_current_user),
) -> dict:
    """Materialize the rows of a DataTable that intersect a drawn region.

    The geometry test pushes into DuckDB when duckdb-spatial is loadable and
    refines in Python with shapely when it is not. Either way the answer is
    spatial; what changes is where the work happens, and the response says
    which through ``spatial_pushdown``. Silently returning an unfiltered or
    arbitrarily shortened row set is the failure this branch exists to avoid.

    Declared ``def``, not ``async def``: a DuckDB clip plus a pandas
    materialization of up to ``MAX_SPATIAL_CLIP_ROWS`` rows is the longest
    blocking body in this module, and it awaits nothing. FastAPI's threadpool
    is where it runs.
    """

    polygon = _decoded_polygon(body.polygon)

    with get_session() as session:
        verify_project_capability(session, body.project_id, user, "ontology.data.write")
        # A clip creates a DataTable, so it is an ingestion path and carries
        # the same IRB gate every other one does (tables/upload.py,
        # files/promote.py, spreadsheet_workspace/sync.py). Without it a
        # project whose protocol has lapsed refuses every upload while still
        # accepting new derived tables through the map.
        verify_project_irb_active(
            session,
            body.project_id,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        verify_project_export_controls(
            session,
            body.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        datatable = visible_table_or_none(session, body.datatable_id)
        if datatable is None or datatable.project_id != body.project_id:
            raise HTTPException(status_code=404, detail="Table not found")

        try:
            geometry_column = geometry_column_name(datatable.columns)
        except SpatialColumnError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc
        if geometry_column is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="table declares no GEOMETRY column to clip",
            )

        try:
            predicate = build_spatial_predicate(
                geometry_column=geometry_column,
                bbox=polygon.bounds,
                polygon_geojson=polygon.geojson_text,
                has_bounds_columns=has_geometry_bounds_columns(datatable.columns),
            )
            projection = _clip_projection(datatable.columns, geometry_column)
        except SpatialColumnError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc
        from backend.core.security.sql_safety import quote_ident
        from backend.core.tables.duckdb.session import query_multi_table_arrow

        # The cap is pushed into DuckDB rather than applied to the frame, so an
        # over-cap clip never materializes. Without it the whole table is read
        # into Arrow and copied by ``to_pandas`` before anything is counted --
        # and ``build_spatial_predicate`` legitimately returns ``TRUE`` when the
        # table has no bounds columns and the spatial extension is unavailable
        # (the air-gapped case), so "the whole table" is the realistic input,
        # not the pathological one. Fetch one extra row to detect overflow.
        arrow_table = query_multi_table_arrow(
            session,
            f"SELECT {projection} FROM {quote_ident(datatable.pg_table_name)} "
            f"WHERE {predicate.sql} LIMIT {MAX_SPATIAL_CLIP_ROWS + 1}",
            [datatable],
            params=predicate.params,
        )

        import pandas as pd

        # Read the overflow flag BEFORE refining. When the predicate could not
        # be pushed down, Python refinement can drop the fetched rows back
        # under the cap while further matches sit beyond the LIMIT -- counting
        # after the refine would call that truncated answer complete.
        clip_overflowed = arrow_table.num_rows > MAX_SPATIAL_CLIP_ROWS
        frame = arrow_table.to_pandas()
        if not predicate.pushed_down:
            if geometry_column not in frame.columns:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail=f"geometry column {geometry_column!r} is absent from the table data",
                )
            keep = refine_wkt_rows(list(frame[geometry_column]), polygon.geometry)
            frame = frame[pd.Series(keep, index=frame.index)]

        row_count = int(len(frame))
        if clip_overflowed:
            # Enforced BEFORE the table is created, so an over-cap clip leaves
            # no partial asset behind for someone to mistake for the answer.
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail=(
                    f"spatial clip matched more than {MAX_SPATIAL_CLIP_ROWS} "
                    "rows; narrow the region"
                ),
            )

        from backend.core.tables.ingestion.core import create_table_from_dataframe

        created = create_table_from_dataframe(
            session,
            body.project_id,
            body.target_table_name,
            frame,
            source_filename="",
        )
        # The clip output must stay clippable. Type inference sees WKT strings
        # and calls the column TEXT, which would make the derived table a
        # dead end for every spatial surface -- so the GEOMETRY declaration is
        # carried across explicitly. Physically nothing changes: a GEOMETRY
        # column is stored as its canonical WKT either way.
        _preserve_geometry_declaration(created, geometry_column)
        session.add(created)
        session.commit()
        return {
            "table_id": str(created.id),
            "row_count": row_count,
            "spatial_pushdown": predicate.pushed_down,
            "bbox_pushdown": predicate.bbox_pushed_down,
            "spatial_extension_available": spatial_available(),
            "polygon_repaired": polygon.repaired,
            "truncated": False,
        }


def _clip_projection(columns: Optional[list[dict]], geometry_column: str) -> str:
    """The SELECT list for a clip: user columns only.

    ``SELECT *`` would carry Lodge's internal bookkeeping columns into the
    derived table, where a fresh ``__row_id`` is about to be assigned and a
    copied one is a lie about provenance. The geometry column itself is user
    data and stays.
    """

    from backend.core.tables.duckdb.spatial import INTERNAL_GEOM_BOUNDS_COLUMNS
    from backend.core.tables.ingestion.core import is_internal_column

    names = [
        str(column["name"])
        for column in columns or []
        if isinstance(column, dict)
        and column.get("name")
        and not is_internal_column(str(column["name"]))
        and str(column["name"]) not in INTERNAL_GEOM_BOUNDS_COLUMNS
    ]
    if geometry_column not in names:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"geometry column {geometry_column!r} is not a readable column",
        )
    from backend.core.security.sql_safety import quote_ident

    return ", ".join(quote_ident(name) for name in names)


def _preserve_geometry_declaration(datatable: Any, geometry_column: str) -> None:
    from backend.core.tables.duckdb.spatial import GEOMETRY_COLUMN_TYPE

    columns = list(datatable.columns or [])
    for index, column in enumerate(columns):
        if isinstance(column, dict) and column.get("name") == geometry_column:
            columns[index] = {**column, "type": GEOMETRY_COLUMN_TYPE}
    datatable.columns = columns
    overrides = dict(datatable.schema_overrides or {})
    overrides[geometry_column] = GEOMETRY_COLUMN_TYPE
    datatable.schema_overrides = overrides


def _decoded_polygon(payload: dict[str, Any]) -> DecodedPolygon:
    """Decode a request polygon, mapping its failure modes onto HTTP."""

    try:
        return decode_request_polygon(payload)
    except PolygonError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    except PolygonSupportUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc


__all__ = [
    "GEO_MAX_RING_VERTICES",
    "GEO_REGION_CANDIDATE_CAP",
    "GEO_REGION_RESULT_CAP",
    "_build_geo_graph_response",
    "router",
]


# How many structures one viewport returns. Bounded like every other geographic
# read, and reported rather than silent: a zone that exists and is not drawn
# reads to an operator as "there is no fence here", which is a worse answer than
# a refusal because nothing on screen says the map is incomplete.
# One world-box answer per pane, not a viewport page: every shape-bound
# type draws as a zone, and a project of routes, fences, and
# weather zones runs to thousands. A viewport fallback on top of a small cap
# swapped the map between two answers on every pan.
GEO_STRUCTURE_CAP = 5000


class GeoStructuresRequest(BaseModel):
    """Which geometry-bound objects fall in this viewport.

    A BBOX, and deliberately not the named-entity stance in ``geo_tracks``
    takes. That rule exists because a path intersects far more boxes than a
    point does, so "which assets moved through this box" is a positional oracle
    that can be shrunk and re-run. A polygon's extent IS the answer being
    drawn -- there is nothing behind it to infer -- and region-select already
    answers shape-shaped questions under exactly the access rules applied below.
    """

    project_id: uuid.UUID
    bbox: tuple[float, float, float, float]
    #: Which types to draw. ``None`` asks for the types the ontology paints
    #: as zones (see ``drawable_zone_types``); a list narrows to those types.
    entity_types: list[str] | None = None
    limit: int = Field(default=GEO_STRUCTURE_CAP, ge=1, le=GEO_STRUCTURE_CAP)
    #: Continue after this entity: the ``next_after`` of the previous page.
    after: uuid.UUID | None = None


@router.post("/geo/structures")
def post_geo_structures(
    body: GeoStructuresRequest,
    user: AuthUser = Depends(get_current_user),
) -> dict:
    """Return the polygons and lines a viewport should draw.

    THE ONLY WAY A GEOMETRY-BOUND OBJECT REACHES THE MAP. A geofence is placed,
    occupied and rule-bound and still invisible without this: the packed graph
    artifact carries a representative POINT per node, so a fence drawn from it
    is a dot in the middle of a ring nobody can see.

    The candidate rows are the caller's own (row-level security, plus the
    embed requirement on a public read) BEFORE any geometry is read, the same
    order region-select uses and for the same reason: every figure here --
    ``structures``, ``total`` -- has to describe the caller's view rather than
    the region, or the count tells an analyst a shape is present without naming
    it, on a box they can redraw as tightly as they like.

    Declared ``def``, not ``async def``: the work is blocking Postgres reads and
    shapely parsing with nothing to await.
    """

    with get_session() as session:
        verify_project_capability(session, body.project_id, user, "ontology.data.read")
        verify_project_export_controls(
            session,
            body.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
        )
        project = session.get(Project, body.project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="Project not found")

        min_lon, min_lat, max_lon, max_lat = body.bbox
        if body.entity_types is None:
            # The caller left the choice to the ontology: every type bound to
            # a shape that has not opted out, plus the fences and routes.
            entity_types = drawable_zone_types(
                geo_bindings_for_project(
                    session, project_id=project.id, tenant_id=project.tenant_id
                )
            )
        else:
            entity_types = [t for t in body.entity_types if t]
        if not entity_types:
            # An empty list is "nothing to draw", never "no filter": the
            # query reads an absent filter as every geometry-bound object.
            return {
                "structures": [],
                "total": 0,
                "truncated": False,
                "limit": body.limit,
                "next_after": None,
            }
        params: dict[str, Any] = {
            "project_id": project.id,
            "tenant_id": project.tenant_id,
            "min_mention_count": 0,
            "min_lon": min_lon,
            "min_lat": min_lat,
            "max_lon": max_lon,
            "max_lat": max_lat,
            # One more than the cap, so "there was more" is observed rather
            # than inferred from a full page.
            "candidate_limit": body.limit + 1,
            **branch_scope_sql_params(),
        }
        if entity_types:
            params["entity_types"] = entity_types

        shaped, truncated = _structure_page(
            session,
            project,
            params,
            body.after,
            body.limit,
            entity_type_filter=bool(entity_types),
        )
        # The cursor is the last row the caller was SHOWN, never the last row
        # read: on a public read the last candidate can be an entity the
        # publisher kept out of embeds, and its id is not the caller's to see.
        # ``_structure_page`` reads on past pages the filter emptied, so a
        # truncated answer always has a visible row to continue from.
        next_after = str(shaped[-1]["entity_id"]) if truncated else None

        # One read for the whole answer: the caller may have named its own
        # types, in which case the catalogue above was never built.
        bindings = geo_bindings_for_project(
            session, project_id=project.id, tenant_id=project.tenant_id
        )
        facts = structure_facts(
            session,
            [(row["entity_id"], str(row["entity_type"] or "")) for row in shaped],
            bindings,
        )
        structures = []
        for row in shaped:
            row_type = str(row["entity_type"] or "")
            payload = structure_payload(
                row["entity_id"],
                row_type,
                facts.get(row["entity_id"], {}),
                str(row["geometry_wkt"]),
                bindings.get(row_type),
            )
            if payload is not None:
                structures.append(payload)

        return {
            "structures": structures,
            # What this page matched for the caller; ``truncated`` and
            # ``next_after`` say more exist.
            "total": len(shaped),
            "truncated": truncated,
            "limit": body.limit,
            "next_after": next_after,
        }


@router.get("/geo/shape-types")
def get_geo_shape_types(
    project_id: uuid.UUID = Query(...),
    user: AuthUser = Depends(get_current_user),
) -> dict:
    """The entity types the map draws as shapes, as ``structures`` decides them.

    The map holds back the dots of these types until their shapes are drawn,
    so a parcel is never first painted as a point at its centroid. Asking the
    server rather than re-deriving the rule in the client keeps one owner of
    the decision: this is ``drawable_zone_types`` over the same bindings the
    structures route reads when the caller leaves the type choice to the
    ontology. Cheap by design, the binding catalogue alone, so it can answer
    beside the graph read rather than after it.
    """

    with get_session() as session:
        verify_project_capability(session, project_id, user, "ontology.data.read")
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )
        project = session.get(Project, project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="Project not found")
        return {
            "entity_types": drawable_zone_types(
                geo_bindings_for_project(
                    session, project_id=project.id, tenant_id=project.tenant_id
                )
            )
        }
