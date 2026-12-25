"""Filling the ground elevations the write path deliberately left unknown.

THE QUEUE IS THE DATA. A placed row with a NULL ``ground_elevation_m`` is the
record that a row needs an elevation, so nothing new is stored to track the
work: no column, no job table, no cursor. That is what makes this affordable to
trigger from a write -- the write records the need by doing nothing at all.

WHY THIS EXISTS AT ALL. The entity-write path may not sample: a DEM fetch
inside the transaction of every entity create and merge is a write lock held
across network I/O on a path a 175k-row merge walks. But "may not fetch" is not
"must wait for somebody to run a backfill", and reading the second out of the
first was a mistake. The write enqueues; this fills; the map converges on its
own after an edit rather than when an operator remembers.

WHY IT MATTERS MORE THAN A COVERAGE PERCENTAGE. The pane applies elevation only
when EVERY drawn mark has one -- a layer has one vertical frame, and two marks
at one place in different frames is worse than a consistent flat map. So a
single unfilled row switches the feature off for the whole viewport. Coverage
is binary, not proportional, which is why converging matters more than
converging quickly.

WHAT THIS DOES NOT DO. A point the DEM genuinely has no coverage for stays NULL
and is therefore re-sampled by every later pass: the queue cannot distinguish
"not filled yet" from "no data here" without storing a third state, and a
column recording failure would be a new place for a stale answer to hide. The
cost is bounded by the process-level tile cache -- one fetch per distinct tile
per process, not per row -- and by the passes being write-triggered rather than
looping.
"""

from __future__ import annotations

import logging
import uuid

from sqlmodel import Session, col, select

from backend.core.ontology.branch_visibility import main_owned_clause
from backend.models.base import utcnow
from backend.models.knowledge.entity_geo_positions import EntityGeoPosition
from backend.modules.ontology.geo.elevation import GroundElevationSampler, sampler_from_settings

logger = logging.getLogger(__name__)

# Rows one pass will fill. Bounds the work of a single message, not the total:
# the actor re-enqueues itself while there is more, so a project with a hundred
# thousand unfilled placements converges in bounded steps rather than in one
# transaction holding a hundred thousand rows.
GROUND_ELEVATION_FILL_BATCH = 500


def fill_missing_ground_elevations(
    session: Session,
    *,
    project_id: uuid.UUID,
    limit: int = GROUND_ELEVATION_FILL_BATCH,
    sampler: GroundElevationSampler | None = None,
) -> int:
    """Fill up to ``limit`` placed rows that have no ground elevation.

    Returns the number of rows filled, which is what tells the caller whether
    to come back for more.

    MAIN SCOPE ONLY, exactly as the ops backfill is. A branch resolves its own
    placement from inside the branch, and a worker whose ambient scope is Main
    rewriting a branch's rows would be writing answers the branch never asked
    for.

    WRITES THROUGH THE ORM, and that is a correctness requirement rather than a
    style choice. ``network_geo_placement_signature`` folds ``max(updated_at)``
    over these rows, and the projection re-materializes ``geo_z`` only when that
    signature moves. A bare ``UPDATE ... SET ground_elevation_m`` would fill the
    sidecar, leave the signature untouched, and leave a correctly populated
    column under a permanently flat map with both halves looking healthy from
    their own end.
    """

    sampler = sampler_from_settings() if sampler is None else sampler
    if not sampler.configured:
        # The default deployment. No terrain source means no elevations, which
        # is a legitimate state and must cost nothing -- not a query, not a
        # connection, and certainly not a fetch.
        return 0

    rows = list(
        session.exec(
            select(EntityGeoPosition)
            .where(col(EntityGeoPosition.project_id) == project_id)
            .where(main_owned_clause(EntityGeoPosition))
            .where(col(EntityGeoPosition.placement_status) == "placed")
            .where(col(EntityGeoPosition.ground_elevation_m).is_(None))
            .order_by(col(EntityGeoPosition.id))
            .limit(limit)
        )
    )
    if not rows:
        return 0

    filled = 0
    now = utcnow()
    for row in rows:
        elevation = sampler.sample(row.lat, row.lon)
        if not sampler.authoritative:
            # The source stopped answering partway through. Everything already
            # written stays; the rest keeps its NULL and will be picked up by a
            # later pass, which is what a NULL means. Writing on regardless
            # would record "no elevation here" for points nobody could ask
            # about.
            logger.warning(
                "ground elevation fill stopped early for project %s: terrain source unavailable",
                project_id,
            )
            break
        if elevation is None:
            # The source answered and has no coverage there. Left NULL rather
            # than recorded, for the reason in the module docstring.
            continue
        row.ground_elevation_m = elevation
        row.updated_at = now
        session.add(row)
        filled += 1
    return filled
