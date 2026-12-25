"""Apply resolved placements into the projection's geographic coordinate space.

``entity_geo_positions`` is placement TRUTH: one row per (entity, branch),
rebuildable from the type's ``geo_binding`` plus the entity's own properties
or, for a type with ``geo_track_binding``, its location history (``geo/writer.py``).
``network_graph_projection_nodes.geo_x``/``geo_y``/``geo_lod_rank`` is the
RENDER READ MODEL: the same nodes the relational pane draws, carrying a second
set of coordinates. This module is the one path between them.

Unplaced nodes keep ``geo_x IS NULL`` and are excluded from every geographic
query by predicate. There is no clamping and no ``(0, 0)`` fallback: a null
island cluster on a facilities map is a correctness bug, not a cosmetic one.

Freshness is its own gate. ``network_geo_placement_signature`` observes only
placement inputs, so a corrected latitude invalidates the map without forcing a
fleet-wide force-layout recompute, and unrelated entity churn does not re-run
placement for nothing.

WHERE THIS MAY BE CALLED FROM
-----------------------------
``apply_geo_placement`` and ``ensure_geo_placement_current`` WRITE, in bulk,
and take ``lock_network_graph_projection`` -- the same projection advisory lock
the materializer and the cache invalidator take. ``pg_advisory_xact_lock`` is
re-grantable to a transaction that already holds it, so calling either from
inside ``materialize_network_graph_projection`` is safe and does not deadlock.

They are safe to call from:

  - ``materialize_network_graph_projection`` (already under the lock),
  - the projection recompute asset and any other worker-side write
    transaction,
  - the write transaction that has just rewritten ``entity_geo_positions``,
  - and, for ``ensure_geo_placement_current`` ONLY, the geographic binary
    artifact read. See below.

``apply_geo_placement`` must still NOT be called from a GET handler: it is
unconditional, so a reader would take the projection lock and rewrite every
placed node on every request.

``ensure_geo_placement_current`` IS called from the geographic artifact read,
and that is a deliberate reversal of what this docstring used to say. The
reason it had to change: placement was otherwise re-applied only by the
materializer, which is gated on the GRAPH revision, so a change that moved the
placement signature and nothing else -- a corrected coordinate, a filled ground
elevation, a bumped ``NETWORK_GRAPH_GEO_PLACEMENT_VERSION`` -- never reached
the projection at all: after both elevation migrations and a full
re-materialization, ``geo_placement_version`` stayed 1 and ``geo_z`` was NULL on
every node while the sidecar held their elevations.
The old rule left the read model detectably stale and detected by nobody.

What makes it affordable is the early return: ``ensure_geo_placement_current``
compares one indexed aggregate and takes no lock when the placement is current,
which is every request except the first after a change. When it is not current
the reader does pay the pass under the lock, in proportion to
the number of nodes. That cost is accepted because
the alternative was a map that stays wrong until an unrelated edit fixes it.

``geo_placement_is_current`` remains the right call for a path that wants to
REPORT staleness rather than repair it, and it is still the only one safe to
call at the reader's branch.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

from sqlalchemy import bindparam, text
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.types import Float
from sqlmodel import Session

from backend.core.network.projections.geo_sql import (
    PROJECTION_PLACEMENTS_OVERLAY,
    PROJECTION_TYPES_OVERLAY,
    bound_types_cte,
    visible_placements_cte,
)
from backend.core.network.projections.signature import (
    NETWORK_GRAPH_GEO_PLACEMENT_VERSION,
    network_geo_placement_signature,
)
from backend.core.network.projections.store import lock_network_graph_projection
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.models.workspaces.network_graph_projections import NetworkGraphProjection

# Edge length of the fixed geographic cell that ``geo_lod_rank`` round-robins
# across. 0.25 degrees is roughly 28 km north-south, so one cell is about one
# metro's industrial footprint.
#
# Fixed, not derived from the data's own extent, for the same reason a tile
# origin must snap to a global grid: a cell grid that moves with the projection
# would make a node's rank depend on which other nodes happen to be placed.
_GEO_LOD_CELL_DEGREES = 0.25

# The placements this projection can see: Main rows plus this branch's rows,
# branch winning, and only for types whose binding is visible to the same
# branch. The overlay itself and the reason it cannot be exact branch scope
# live in `geo_sql`; the branch here is the PROJECTION's own, bound as
# `:project_branch_id`, because this module also runs on a worker where the
# ambient scope is whatever the drain last set.
#
# The binding join is what lets a branch take a type OFF its map. A branch that
# clears a `geo_binding` can only delete its own placement rows; Main's rows,
# written while Main still had the binding, come back through the overlay, and
# without this join the branch keeps rendering facilities under a binding it
# deleted -- the silently-wrong-map failure this module exists to prevent.
#
# `network_geo_placement_signature` observes both inputs (placement rows AND
# the type registry, at the same overlay), so the gate still moves for every
# change the writer can act on.
_GEO_PLACEMENT_CTES = f"""{bound_types_cte(branch_predicate=PROJECTION_TYPES_OVERLAY)},{
    visible_placements_cte(
        columns=("lon", "lat", "ground_elevation_m"),
        branch_predicate=PROJECTION_PLACEMENTS_OVERLAY,
        placed_only=True,
        bound_types_only=True,
    )
}"""

# Retract coordinates from nodes whose entity is no longer placed. Without
# this, unbinding a type or deleting a placement leaves the old point on the
# map forever, which is the same silently-wrong-map failure as a stale
# coordinate.
_CLEAR_UNPLACED_SQL = f"""
    WITH {_GEO_PLACEMENT_CTES}
    UPDATE network_graph_projection_nodes node
       SET geo_x = NULL,
           geo_y = NULL,
           geo_z = NULL,
           geo_lod_rank = NULL,
           updated_at = now()
     WHERE node.projection_id = :projection_id
       AND node.geo_x IS NOT NULL
       AND NOT EXISTS (
            SELECT 1
              FROM visible_placements placement
             WHERE placement.entity_id = node.entity_id
       )
"""

# `geo_lod_rank` is the geographic answer to a relational assumption.
#
# `lod_rank` is a GLOBAL degree rank. That samples a relational viewport fairly
# because the force layout co-locates a bounding box with a community, so the
# global top-N inside a box is the box's own top-N. Geographic density is
# metro-clustered instead: a global rank inside a Dallas or a Huntsville box
# returns the primes and hides exactly the single-source small suppliers a
# readiness question is about.
#
# So rank WITHIN a fixed cell first, then interleave: every cell contributes
# its top node before any cell contributes its second. A node budget of N over
# a national view yields breadth across metros rather than depth in one.
# Within a cell the order is degree then global rank, which is the right local
# answer -- the prime IS the most important thing in its own cell.
_APPLY_PLACEMENT_SQL = f"""
    WITH {_GEO_PLACEMENT_CTES},
    celled AS (
        SELECT placement.entity_id,
               placement.lon,
               placement.lat,
               placement.ground_elevation_m,
               node.degree,
               node.lod_rank,
               row_number() OVER (
                   PARTITION BY
                       floor(placement.lat / :cell_degrees),
                       floor(placement.lon / :cell_degrees)
                   ORDER BY node.degree DESC, node.lod_rank ASC, placement.entity_id ASC
               ) AS cell_rank
          FROM visible_placements placement
          JOIN network_graph_projection_nodes node
            ON node.entity_id = placement.entity_id
           AND node.projection_id = :projection_id
    ),
    ranked AS (
        SELECT celled.entity_id,
               celled.lon,
               celled.lat,
               celled.ground_elevation_m,
               (row_number() OVER (
                   ORDER BY
                       celled.cell_rank ASC,
                       celled.degree DESC,
                       celled.lod_rank ASC,
                       celled.entity_id ASC
               ) - 1)::integer AS geo_lod_rank
          FROM celled
    )
    UPDATE network_graph_projection_nodes node
       SET geo_x = ranked.lon,
           geo_y = ranked.lat,
           -- Carried in the SAME statement as the coordinates it belongs to.
           -- Split across two passes, a node could hold this pass's latitude
           -- and the last pass's ground height, which is a mark floating over
           -- terrain it is no longer standing on and nothing to say so.
           geo_z = ranked.ground_elevation_m,
           geo_lod_rank = ranked.geo_lod_rank,
           updated_at = now()
      FROM ranked
     WHERE node.projection_id = :projection_id
       AND node.entity_id = ranked.entity_id
"""

# Placed nodes, and nodes whose type IS bound but which have no usable
# coordinate. The second number is the one that matters operationally: an
# unplaceable count nobody can see is a silent wrong map, so the pane chrome
# reports it.
#
# "Bound but unplaced" is counted from the TYPE registry rather than from
# `entity_geo_positions`; see `geo_sql.bound_types_select` for why.
_PLACEMENT_COUNTS_SQL = f"""
    WITH {bound_types_cte(branch_predicate=PROJECTION_TYPES_OVERLAY)}
    SELECT
        count(*) FILTER (WHERE node.geo_x IS NOT NULL)::integer AS placed_node_count,
        count(*) FILTER (
            WHERE node.geo_x IS NULL AND bound_type.name IS NOT NULL
        )::integer AS unplaceable_node_count
    FROM network_graph_projection_nodes node
    JOIN entities entity ON entity.id = node.entity_id
    LEFT JOIN bound_types bound_type
      ON bound_type.name = entity.entity_type
     AND bound_type.geo_binding <> '{{}}'::jsonb
    WHERE node.projection_id = :projection_id
"""


@dataclass(frozen=True)
class GeoPlacementStats:
    """What one placement pass did, for the pane chrome and the run record."""

    placed_node_count: int
    unplaceable_node_count: int
    cleared_node_count: int
    signature: str
    version: int
    elapsed_sec: float

    def metadata(self) -> dict[str, Any]:
        return {
            "placed_node_count": self.placed_node_count,
            "unplaceable_node_count": self.unplaceable_node_count,
            "cleared_node_count": self.cleared_node_count,
            "signature": self.signature,
            "version": self.version,
            "elapsed_sec": self.elapsed_sec,
        }


# The largest projection whose placement will be re-applied INSIDE a read.
#
# DERIVED, NOT GUESSED, from the only measurement anyone has taken of this
# pass: about 87 microseconds per node on a small projection. Held to a budget of roughly 400ms
# of lock inside a request, that is 4,600 nodes; rounded down to 4,000 for the margin.
#
# The extrapolation is linear from ONE point and is therefore an OVER-estimate:
# that projection was small enough that query planning and the CTEs dominate, so the
# marginal per-node cost is certainly lower than 87us and the real ceiling is
# higher. It is deliberately not tuned up on that reasoning -- re-measure at a
# few thousand nodes before raising it, and put the new number here.
#
# WHY THERE IS A CAP AT ALL. This pass runs under the projection advisory lock,
# so its duration is not a slow request, it is a window in which every other
# reader of that projection queues. At 200k nodes the same extrapolation gives
# 17 seconds.
# The DEM fetch was ruled out of the write path for holding a lock across work
# the transaction does not control; an unbounded linear pass inside a read is
# the same shape with a different constant.
MAX_INLINE_GEO_PLACEMENT_NODES = 4_000


def geo_work_fits_inline(projection: NetworkGraphProjection) -> bool:
    """Whether per-node geographic work on this projection may run inside a read.

    One definition of "small" for the two per-node passes a geographic read
    can run: the placement repair (the measured one, see the constant) and
    the window packing that follows it. They are different passes, but a
    projection that is small enough to re-place inside a request is small
    enough to pack inside it, and a single bound means the read either does
    both inline or hands both to the worker.
    """

    return projection.node_count < MAX_INLINE_GEO_PLACEMENT_NODES


def refresh_geo_placement_for_read(
    session: Session,
    *,
    projection: NetworkGraphProjection,
) -> bool:
    """Make a geographic read's coordinates current, or arrange for it later.

    Returns True when the caller is about to serve current coordinates, False
    when it is serving one stale render and a refresh has been enqueued.

    THE SPLIT IS ON SIZE, and both halves are answers to the same question --
    how long may a reader hold the projection lock:

    * below :data:`MAX_INLINE_GEO_PLACEMENT_NODES` the pass runs here, so every
      project anyone is actually looking at is correct on the FIRST read with
      no staleness window at all;
    * at or above it the pass is handed to the worker and this read serves the
      artifact it already has. One stale render on a projection large enough
      that nobody is watching a single facility's altitude is a better trade
      than a fleet of readers queued behind a seventeen-second lock.

    Called by BOTH geographic surfaces. Refreshing one and not the other makes
    two surfaces disagree about the same projection, which is a difference a
    reader can detect -- see ``test_network_geo_surface_sweep``.
    """

    if _placement_signature_is_current(session, projection=projection):
        return True
    if geo_work_fits_inline(projection) and _claim_projection_without_waiting(
        session, projection=projection
    ):
        apply_geo_placement(session, projection=projection)
        return True
    from backend.modules.ontology.geo.elevation_enqueue import (
        enqueue_project_geo_refresh,
    )

    enqueue_project_geo_refresh(projection.project_id)
    return False


def _claim_projection_without_waiting(
    session: Session,
    *,
    projection: NetworkGraphProjection,
) -> bool:
    """Take the projection lock and row for an inline pass, or report busy.

    A reader must never queue behind a writer. The graph materializer holds
    this lock and the projection row for minutes on a large project; readers
    that waited sat on API worker threads until the pool ran dry and every
    request, on every project, slowed to seconds. Busy means: serve the
    current coordinates and let the worker refresh them, the same trade the
    size split above already makes.
    """

    if session.get_bind().dialect.name != "postgresql":
        return True
    lock_key = f"network_graph_projection:{projection.tenant_id or ''}:{projection.project_id}"
    if not session.execute(
        text("SELECT pg_try_advisory_xact_lock(hashtextextended(:lock_key, 0))"),
        {"lock_key": lock_key},
    ).scalar():
        return False
    return (
        session.execute(
            text("SELECT id FROM network_graph_projections WHERE id = :id FOR UPDATE SKIP LOCKED"),
            {"id": projection.id},
        ).first()
        is not None
    )


def geo_placement_is_current(
    session: Session,
    *,
    projection: NetworkGraphProjection,
) -> bool:
    """Read-only freshness check, answered FOR THE READER. Safe from a GET.

    One indexed aggregate, no lock, no write. This is what a read path uses to
    decide whether the geographic coordinates it is about to serve are current;
    repairing them is a writer's job.

    A projection built for another branch is never current for this reader,
    whatever its stored signature says. ``load_network_graph_projection`` hands
    a branch Main's projection when the branch has none of its own, and Main's
    coordinates do not carry the branch's placements or its binding edits.
    Comparing signatures alone would compare the projection against the branch
    it was BUILT for and report a map that is missing the reader's own work as
    current -- while ``api/network/geo``'s region-select and placement-report
    queries answer at the reader's branch, so the pane would disagree with
    itself and say nothing was wrong.
    """

    if projection.project_branch_id != current_project_branch_id():
        return False
    return _placement_signature_is_current(session, projection=projection)


def ensure_geo_placement_current(
    session: Session,
    *,
    projection: NetworkGraphProjection,
) -> GeoPlacementStats | None:
    """Re-apply placement if any placement input moved. Returns None if fresh.

    WRITES. Takes the projection advisory lock. See the module docstring for
    the call sites where that is safe.

    Decided at the PROJECTION's branch, not the reader's: this is the writer's
    question, and the writer can only ever rewrite the coordinates of the
    branch the projection belongs to. Asking the reader's question here would
    make a worker whose ambient scope is Main rewrite a branch projection on
    every pass, forever.
    """

    if _placement_signature_is_current(session, projection=projection):
        return None
    return apply_geo_placement(session, projection=projection)


def _placement_signature_is_current(
    session: Session,
    *,
    projection: NetworkGraphProjection,
) -> bool:
    return projection.geo_placement_signature == _current_signature(
        session,
        projection=projection,
    )


def apply_geo_placement(
    session: Session,
    *,
    projection: NetworkGraphProjection,
) -> GeoPlacementStats:
    """Rewrite the projection's geographic coordinates from placement truth.

    Unconditional: the caller has already decided the pass is needed (or, in
    the materializer's case, has just replaced every node row, so every
    ``geo_x`` is NULL and there is nothing to compare against).

    Sets the four ``geo_*`` columns on ``projection`` and leaves
    ``metadata_json`` alone. ``metadata_json`` is rewritten wholesale by both
    ``materialize_network_graph_projection`` and
    ``invalidate_network_graph_projection_cache``, so a read-modify-write of it
    here would be clobbered by either; the dedicated columns are the authority
    and the materializer folds the timing breadcrumb into its own single
    assignment.
    """

    started = time.perf_counter()
    lock_network_graph_projection(
        session,
        project_id=projection.project_id,
        tenant_id=projection.tenant_id,
    )
    # Read the signature BEFORE writing, and store that value. A placement
    # writer does not hold this lock, so one landing mid-pass must leave the
    # projection looking stale rather than falsely fresh.
    signature = _current_signature(session, projection=projection)
    params = _placement_params(projection)
    cleared = session.execute(_clear_unplaced_sql(), params)
    session.execute(_apply_placement_sql(), {**params, "cell_degrees": _GEO_LOD_CELL_DEGREES})
    counts = session.execute(_placement_counts_sql(), params).one()

    projection.geo_placement_signature = signature
    projection.geo_placement_version = NETWORK_GRAPH_GEO_PLACEMENT_VERSION
    projection.geo_node_count = int(counts.placed_node_count or 0)
    projection.geo_unplaceable_count = int(counts.unplaceable_node_count or 0)
    session.add(projection)
    return GeoPlacementStats(
        placed_node_count=projection.geo_node_count,
        unplaceable_node_count=projection.geo_unplaceable_count,
        cleared_node_count=int(getattr(cleared, "rowcount", 0) or 0),
        signature=signature,
        version=NETWORK_GRAPH_GEO_PLACEMENT_VERSION,
        elapsed_sec=round(time.perf_counter() - started, 3),
    )


def _current_signature(
    session: Session,
    *,
    projection: NetworkGraphProjection,
) -> str:
    # The projection's OWN branch, not the ambient branch scope: this function
    # also runs on a worker, where the ambient scope is whatever the drain set
    # and the projection row is the only statement of which branch these
    # coordinates belong to.
    return network_geo_placement_signature(
        session,
        project_id=projection.project_id,
        tenant_id=projection.tenant_id,
        project_branch_id=projection.project_branch_id,
    )


def _placement_params(projection: NetworkGraphProjection) -> dict[str, object]:
    return {
        "projection_id": projection.id,
        "project_id": projection.project_id,
        "tenant_id": projection.tenant_id,
        "project_branch_id": projection.project_branch_id,
    }


def _placement_binds() -> list[Any]:
    return [
        bindparam("projection_id", type_=PG_UUID(as_uuid=True)),
        bindparam("project_id", type_=PG_UUID(as_uuid=True)),
        bindparam("tenant_id", type_=PG_UUID(as_uuid=True)),
        bindparam("project_branch_id", type_=PG_UUID(as_uuid=True)),
    ]


def _clear_unplaced_sql():
    return text(_CLEAR_UNPLACED_SQL).bindparams(*_placement_binds())


def _apply_placement_sql():
    return text(_APPLY_PLACEMENT_SQL).bindparams(
        *_placement_binds(),
        bindparam("cell_degrees", type_=Float()),
    )


def _placement_counts_sql():
    return text(_PLACEMENT_COUNTS_SQL).bindparams(*_placement_binds())


__all__ = [
    "GeoPlacementStats",
    "apply_geo_placement",
    "ensure_geo_placement_current",
    "geo_placement_is_current",
]
