"""The one answer to "which entities are inside this shape".

Region select asks it about a ring an analyst just drew; the geofence sweep
asks it about a ring somebody saved as an object months ago. They are the same
question and they must not be two implementations, because the thing that
would drift between them is the containment predicate itself -- and a fence
that decides "inside" differently from the lasso beside it produces alerts an
operator cannot reproduce by drawing the same shape.

Two stages, in this order, and the order is the performance story:

1. :func:`region_candidates` -- an indexed envelope OVERLAP in Postgres,
   capped. Overlap, not containment: a footprint or a corridor straddling the
   boundary is inside the question, and stage two decides it exactly.
2. :func:`refine_candidates` -- shapely, exactly, over the capped set. The
   test is ``intersects``, never ``within``: a shape straddling the boundary
   is part of the region somebody drew around it, and a point exactly on the
   boundary counts as inside.

Branch scope is spelled out here rather than left to the ORM listener.
``entity_geo_positions`` is in ``EXACT_BRANCH_SCOPE_TABLES``, so an ORM select
inside a branch sees only that branch's rows -- and a branch projection is
built from MAIN entities, whose placements carry no branch id. Read through the
ORM, every facility would vanish from the map the moment anyone opened a
branch. :func:`placement_scope_sql` carries the same overlay
``core/network/projections/geo_placement`` uses, so the read model and the
placement gate agree about what is visible.
"""

from __future__ import annotations

import uuid
from typing import Any, Mapping, Sequence

from sqlalchemy import text
from sqlmodel import Session

from backend.core.network.projections.geo_sql import bound_types_cte
from backend.core.ontology.branch_scope import (
    branch_overlay_predicate_sql,
    branch_resource_overlay_predicate_sql,
    current_project_branch_id,
)
from backend.core.ontology.branch_visibility import branch_owned_sql, main_owned_sql
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.geo.polygon import DecodedPolygon, prepared_geometry
from backend.modules.permissions.data_access.operation_gate import operation_admitted_sql
from backend.modules.permissions.data_access.rules import AccessOperation

# How many placement rows the envelope probe may return before the exact
# refine runs. Above it the caller says so rather than returning a silently
# short list: an analyst cannot tell a region holding 200 facilities from a
# region holding 400,000 whose tail was dropped.
GEO_REGION_CANDIDATE_CAP = 250_000

# These SQL strings are built PER REQUEST, not at import. The overlay helpers
# read the checked-out branch from a contextvar, so folding them into a module
# constant would freeze whatever scope happened to be active when the module
# was first imported -- in practice Main, permanently, for every branch.


def placement_scope_sql(alias: str) -> str:
    """The placements this request can see, as predicates on the BASE TABLE.

    Main rows plus the checked-out branch's, branch winning -- the same overlay
    ``geo_placement`` applies, expressed so every term is a searchable
    predicate on ``entity_geo_positions`` itself.

    It used to be a ``DISTINCT ON (entity_id)`` CTE with the branch row sorted
    first. That is correct but unusable: the caller's own filters (the
    bounding box, ``placement_status``) then sat ABOVE the CTE on its output
    columns, across a sort, so neither the partial ``placed`` predicate nor the
    envelope key columns of ``ix_entity_geo_positions_bbox`` were eligible and
    every drawn region cost a full scan plus a full sort of the project's
    placements.

    The shadowing rule is preserved by an ANTI-JOIN rather than by the sort,
    and the distinction matters: pushing the caller's filters INTO the old CTE
    would have broken it, because a branch row that falls outside the drawn box
    (or that is not ``placed``) would stop shadowing its Main counterpart and
    the Main position would reappear in the branch's answer. The anti-join
    subquery therefore carries NO filter beyond identity -- a branch row
    shadows its Main row whatever it says.

    ``NOT EXISTS`` over ``uq_entity_geo_positions_entity_branch`` is a unique
    index probe, and it only runs for rows that already survived the box.

    The tenant test is spelled out rather than written ``IS NOT DISTINCT
    FROM``: that operator is not btree-searchable, so it broke the leading
    ``(project_id, tenant_id)`` pair at column two. Same form
    ``signature.py`` uses.
    """

    tenant = f"(:tenant_id IS NULL AND {alias}.tenant_id IS NULL) OR {alias}.tenant_id = :tenant_id"
    scope = f"""
        {alias}.project_id = :project_id
       AND ({tenant})"""
    main_owned = main_owned_sql(alias, table="entity_geo_positions")
    if current_project_branch_id() is None:
        return f"""{scope}
       AND {main_owned}"""
    branch_owned = branch_owned_sql(
        alias, param="current_project_branch_id", table="entity_geo_positions"
    )
    shadow_owned = branch_owned_sql(
        "shadow", param="current_project_branch_id", table="entity_geo_positions"
    )
    return f"""{scope}
       AND (
            {branch_owned}
            OR (
                {main_owned}
                AND NOT EXISTS (
                    SELECT 1
                      FROM entity_geo_positions shadow
                     WHERE shadow.entity_id = {alias}.entity_id
                       AND {shadow_owned}
                )
            )
       )"""


def bound_types_cte_sql() -> str:
    """The ``bound_types`` CTE, and the join that makes a placement real.

    A placement row exists only because a ``geo_binding`` produced it, so a
    reader who cannot see the binding must not see the placement either. That
    rule is not decorative here: unbinding a type inside a branch can delete
    only the BRANCH's own placement rows, and Main's rows -- written while Main
    still had the binding -- come straight back through the overlay in
    :func:`placement_scope_sql`. Without this join the branch keeps returning
    facilities under a binding it deleted, on exactly the surfaces an analyst
    uses to check the map.

    Shared with the projection's own placement pass
    (``projections/geo_placement``) through ``projections/geo_sql`` so the two
    cannot drift into two answers to "is this type on the map". The branch
    predicate is request-scoped, so the CTE is built per request rather than
    folded into a module constant.
    """

    predicate = branch_overlay_predicate_sql(
        "definition", table="entity_type_definitions", resource_kind="entity_type"
    )
    return f"WITH{bound_types_cte(branch_predicate=predicate)}"


# The join half of :func:`bound_types_cte_sql`. ``geo_binding`` is NULL for a
# type that never declared one and ``'{}'`` for one whose binding was cleared,
# and neither is a binding: ``<>`` rejects the empty object and evaluates to
# NULL (so, rejects) for the null.
_BOUND = "bound_type.geo_binding <> '{}'::jsonb"
BOUND_TYPE_JOIN = f"""
          JOIN bound_types bound_type
            ON bound_type.name = entity.entity_type
           AND {_BOUND}"""


def bound_type_names_sql() -> str:
    """The names of the types bound to the map in the reader's view."""

    return f"""{bound_types_cte_sql()}
        SELECT bound_type.name FROM bound_types bound_type WHERE {_BOUND}"""


def region_candidates(
    session: Session,
    params: Mapping[str, Any],
    *,
    entity_type_filter: bool,
    operation: AccessOperation = "read",
    exclude_entity_types: bool = False,
    geometry_only: bool = False,
) -> list[dict[str, Any]]:
    """Envelope prefilter over the visible placements, in ``entity_id`` order.

    Returns at most ``params["candidate_limit"]`` rows, each with
    ``entity_id``, ``lon``, ``lat``, ``geometry_wkt`` and ``entity_type``.
    ``params`` binds ``project_id``, ``tenant_id``, ``min_mention_count``, the
    four envelope ordinates and ``candidate_limit``, plus
    :func:`branch_scope_sql_params`; the ``operation`` gate binds its own
    parameters. An optional ``after_entity_id`` continues a capped
    read: rows come in ``entity_id`` order, so binding the last id of the
    previous page returns the next page with nothing skipped or repeated.

    Two single-table statements, joined here, and never one SQL join. Written
    as a join, the plan rests on the row estimates for the project, and a
    project loaded since the last ANALYZE estimates one row on every side. The
    planner can then choose a nested loop that rescans every project placement
    for each entity, row-level security filters included. Autoanalyze waits for
    a tenth of the table to change, so every bulk load opens that window. Each statement below
    reads one table once whatever the estimates say, and the join is a dictionary probe.

    1. Placements: ``entity_geo_positions`` under :func:`placement_scope_sql`,
       envelope OVERLAP, not containment. A footprint or a corridor straddling
       the drawn boundary is inside the question, and the exact refine decides.
       For a point placement the envelope ordinates equal the point, so one
       predicate serves both binding kinds. The ordinates are compared
       directly: ``ck_entity_geo_position_coords`` requires all four on every
       ``placed`` row, so ``ix_entity_geo_positions_bbox`` bounds the scan.
    2. Entities: the page's ids by primary key, with the archive, mention,
       branch, type and access tests.

    Bound types first. A placement row exists only because a ``geo_binding``
    produced it, so a reader who cannot see the binding must not see the
    placement either (see :func:`bound_types_cte_sql`); the type test in stage
    two admits only types bound in the reader's view.

    Access is decided in the entity read, so a response's ``candidate_count``,
    its refine and its ids all come from one list: row-level security withholds
    placements and entities the caller cannot read (a ring drawn tightly around
    a protected facility counts nothing), and a non-read ``operation`` or a
    public read also excludes entities that operation refuses. A system sweep
    (the geofence occupancy pass) runs on a connection the policies do not
    apply to, so it still sees every placement a safety rule watches.

    ``geometry_only`` keeps only placements that actually carry a shape, and it
    belongs HERE rather than in a caller's list comprehension. The read is
    capped, so filtering afterwards spends the cap on point placements and then
    discards them: a viewport holding 600 point-placed facilities and three
    geofences filled every slot with points and answered "no shapes here, not
    truncated". That is the answer the structures route calls worse than a
    refusal, and on an exclusion zone it fails in the wrong direction.

    ``exclude_entity_types`` drops a caller-supplied type array. The geofence
    sweep passes the fence type itself: a fence's own footprint trivially
    intersects its own ring, so without this every fence would report itself as
    a permanent occupant and "a truck entered the yard" would arrive with the
    yard in the payload.
    """

    limit = int(params["candidate_limit"])
    admitted_types = _admitted_types(
        session,
        params,
        entity_type_filter=entity_type_filter,
        exclude_entity_types=exclude_entity_types,
    )
    if not admitted_types or limit <= 0:
        return []
    placement_sql = text(_placement_page_sql(geometry_only=geometry_only))
    entity_predicate, operation_params = _operation_predicate(operation)
    entity_sql = text(_admitted_entities_sql(entity_predicate))
    # The nil UUID sorts before every id, so a first page and a continued
    # page share one statement.
    after = params.get("after_entity_id") or uuid.UUID(int=0)
    rows: list[dict[str, Any]] = []
    while True:
        page_limit = limit - len(rows)
        placements = (
            session.execute(
                placement_sql, {**params, "after_entity_id": after, "page_limit": page_limit}
            )
            .mappings()
            .all()
        )
        if placements:
            entity_types = {
                row["entity_id"]: row["entity_type"]
                for row in session.execute(
                    entity_sql,
                    {
                        **params,
                        **operation_params,
                        "candidate_ids": [placement["entity_id"] for placement in placements],
                        "admitted_entity_types": admitted_types,
                    },
                ).mappings()
            }
            rows.extend(
                {**placement, "entity_type": entity_types[placement["entity_id"]]}
                for placement in placements
                if placement["entity_id"] in entity_types
            )
        if len(placements) < page_limit or len(rows) >= limit:
            return rows
        after = placements[-1]["entity_id"]


def _admitted_types(
    session: Session,
    params: Mapping[str, Any],
    *,
    entity_type_filter: bool,
    exclude_entity_types: bool,
) -> list[str]:
    """The bound types in the reader's view, narrowed by the caller's lists."""

    names = set(session.execute(text(bound_type_names_sql()), params).scalars())
    if entity_type_filter:
        names &= set(params["entity_types"])
    if exclude_entity_types:
        names -= set(params["exclude_entity_types"])
    return sorted(names)


def _placement_page_sql(*, geometry_only: bool) -> str:
    geometry_clause = (
        "AND placement.geometry_wkt IS NOT NULL AND placement.geometry_wkt <> ''"
        if geometry_only
        else ""
    )
    return f"""
        SELECT placement.entity_id AS entity_id,
               placement.lon AS lon,
               placement.lat AS lat,
               placement.geometry_wkt AS geometry_wkt
          FROM entity_geo_positions placement
         WHERE {placement_scope_sql("placement")}
           AND placement.placement_status = 'placed'
           AND placement.max_lat >= :min_lat
           AND placement.min_lat <= :max_lat
           AND placement.max_lon >= :min_lon
           AND placement.min_lon <= :max_lon
           AND placement.entity_id > :after_entity_id
           {geometry_clause}
         ORDER BY placement.entity_id
         LIMIT :page_limit
    """


def _admitted_entities_sql(operation_clause: str) -> str:
    return f"""
        SELECT entity.id AS entity_id, entity.entity_type AS entity_type
          FROM entities entity
         WHERE entity.id = ANY(CAST(:candidate_ids AS uuid[]))
           AND entity.project_id = :project_id
           AND entity.archived_at IS NULL
           AND entity.mention_count >= :min_mention_count
           AND entity.entity_type = ANY(CAST(:admitted_entity_types AS text[]))
           AND {branch_resource_overlay_predicate_sql("entity", resource_kind="entity")}
           AND {operation_clause}
    """


# The ids the operation's denial probe considers: the page being admitted. It
# must cover every value ``entity.id`` can take in that statement and must not
# reference the row, so the probe runs once per page.
_PAGE_ENTITY_IDS_SQL = "SELECT unnest(CAST(:candidate_ids AS uuid[]))"


def _operation_predicate(operation: AccessOperation) -> tuple[str, dict[str, object]]:
    return operation_admitted_sql(
        kind=AssetKind.ENTITY,
        id_sql="entity.id",
        candidate_ids_sql=_PAGE_ENTITY_IDS_SQL,
        operation=operation,
        prefix="region_operation",
    )


def refine_candidates(
    candidates: Sequence[Any],
    polygon: DecodedPolygon,
) -> list[tuple[uuid.UUID, str]]:
    """Exact containment for each candidate against the prepared region.

    ``intersects``, not ``within``, and that decision is made ONCE, here, for
    both the drawn lasso and the saved fence. Two implementations of it would
    let a fence and the lasso an operator drew to check it disagree about a
    truck sitting on the boundary line, which is the answer nobody could debug.
    """

    from shapely import from_wkt
    from shapely.geometry import Point

    region = prepared_geometry(polygon.geometry)
    matched: list[tuple[uuid.UUID, str]] = []
    for row in candidates:
        wkt_value = row["geometry_wkt"]
        geometry = None
        if isinstance(wkt_value, str) and wkt_value.strip():
            try:
                geometry = from_wkt(wkt_value)
            except Exception:
                geometry = None
        if geometry is None:
            lon, lat = row["lon"], row["lat"]
            if lon is None or lat is None:
                # The DB CHECK forbids a placed row without coordinates, so
                # this is unreachable through the writer. Skipping rather than
                # asserting keeps a hand-repaired row from 500-ing the pane.
                continue
            geometry = Point(float(lon), float(lat))
        if region.intersects(geometry):
            matched.append((row["entity_id"], str(row["entity_type"] or "")))
    return matched


__all__ = [
    "BOUND_TYPE_JOIN",
    "GEO_REGION_CANDIDATE_CAP",
    "bound_types_cte_sql",
    "placement_scope_sql",
    "refine_candidates",
    "bound_type_names_sql",
    "region_candidates",
]
