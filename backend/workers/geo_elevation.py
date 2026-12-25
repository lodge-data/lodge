"""The worker that brings a project's geographic read model current.

Two jobs, one message, because they are two halves of the same sentence and
both are triggered by the same staleness: fill the ground elevations the write
path deliberately did not fetch, then re-apply placement so the projection --
and the packed artifact the pane actually draws -- carries what was filled.

On the ``maintenance`` queue rather than a queue of its own, and that is a
deployment decision rather than a taxonomy one: a queue name no deployment
lists is silently orphaned wherever ``LODGE_WORKER_QUEUES`` is pinned, and an
orphaned queue presents as "the feature just never runs" -- the exact silence
this whole feature is built to remove. ``maintenance`` already carries
background repair work of this shape.
"""

from __future__ import annotations

import logging
import uuid

import dramatiq
from sqlmodel import col, select

import backend.workers.runtime as runtime
from backend.core.network.projections.geo_placement import ensure_geo_placement_current
from backend.core.network.projections.geo_prewarm import prewarm_network_graph_geo_world_artifact
from backend.models.workspaces.network_graph_projections import NetworkGraphProjection
from backend.modules.ontology.geo.elevation import sampler_from_settings
from backend.modules.ontology.geo.elevation_enqueue import claim_fill_queue, fill_slot
from backend.modules.ontology.geo.elevation_fill import (
    GROUND_ELEVATION_FILL_BATCH,
    fill_missing_ground_elevations,
)

logger = logging.getLogger(__name__)

# How many batches one message will work through before handing off to a fresh
# message. Bounds the time a single actor invocation holds a worker slot on a
# project with a hundred thousand unfilled placements, without turning
# convergence into one message per 500 rows.
MAX_FILL_BATCHES_PER_MESSAGE = 20
#: How long a fill waits before trying again while another fill of the same
#: project runs.
FILL_BUSY_RETRY_MS = 30_000


@dramatiq.actor(queue_name="background", max_retries=0, time_limit=1_800_000)  # 30 minutes
def fill_ground_elevations(
    project_id: str,
    project_branch_id: str | None = None,
) -> None:
    """Fill this project's missing ground elevations, in committed batches.

    ``max_retries=0`` because the work is idempotent and self-describing: the
    queue IS the set of placed rows with no elevation, so a message that fails
    halfway leaves the rest of the queue exactly where the next message will
    find it. A retry would add nothing that the next write's enqueue does not.

    Commits per batch rather than at the end, so a long fill neither holds one
    transaction open across hundreds of DEM fetches nor loses everything it
    sampled when the source goes down at row 40,000.
    """

    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.core.project_branches.runtime import resolve_project_branch_argument

    try:
        branch_id = resolve_project_branch_argument(project_branch_id)
    except ValueError:
        logger.warning("Invalid elevation project_branch_id=%r", project_branch_id)
        return

    project = uuid.UUID(project_id)
    with selected_branch_scope(branch_id), fill_slot(project, branch_id) as turn:
        if turn == "wait":
            # Another fill of this project is running and this message is the
            # one queued behind it: run once that fill is done.
            fill_ground_elevations.send_with_options(
                args=(project_id, project_branch_id), delay=FILL_BUSY_RETRY_MS
            )
            return
        if turn == "covered":
            return
        _fill_ground_elevations(
            project,
            project_branch_id=str(branch_id) if branch_id is not None else None,
        )


def _fill_ground_elevations(
    project: uuid.UUID,
    *,
    project_branch_id: str | None,
) -> None:
    """Converge one project's elevation and placement state in its branch."""

    # Checked ONCE, before any session is opened: the default deployment has no
    # terrain source, so there is nothing to FILL. The placement refresh below
    # still runs, because a read over the inline cap enqueues this message for
    # a projection whose coordinates are stale whether or not elevation is
    # configured anywhere.
    sampler = sampler_from_settings()

    filled_total = 0
    if not sampler.configured:
        _refresh_placement(project)
        return
    for _batch in range(MAX_FILL_BATCHES_PER_MESSAGE):
        with runtime.get_session() as session:
            filled = fill_missing_ground_elevations(
                session,
                project_id=project,
                limit=GROUND_ELEVATION_FILL_BATCH,
                sampler=sampler,
            )
            session.commit()
        filled_total += filled
        if filled < GROUND_ELEVATION_FILL_BATCH:
            # Either the queue is empty or the source stopped answering. Both
            # are reasons to stop asking now; a later write re-enqueues.
            break
    else:
        # More to do than one message should carry. Hand off rather than run on:
        # the next message starts with a fresh time limit and a fresh worker
        # slot, and the queue it reads is the same rows.
        if claim_fill_queue(project, uuid.UUID(project_branch_id) if project_branch_id else None):
            fill_ground_elevations.send(str(project), project_branch_id)

    if filled_total:
        logger.info(
            "filled %d ground elevations for project %s",
            filled_total,
            project,
        )
    # ALWAYS, and after the fill rather than before it: the fill moves
    # updated_at, which moves the placement signature, and this is the pass
    # that carries the result onto the projection as geo_z. Skipping it when
    # nothing was filled would strand the other caller -- a geographic read
    # above the inline cap, whose whole reason for sending this message is a
    # placement that needs re-applying.
    _refresh_placement(project)


def _refresh_placement(project_id: uuid.UUID) -> None:
    """Re-apply placement for this project's projections, if any moved.

    Worker-side, which is where an unconditional bulk pass belongs: the same
    work inside a read is capped at ``MAX_INLINE_GEO_PLACEMENT_NODES`` for the
    lock it holds, and this is the path that work is handed to above the cap.
    """

    with runtime.get_session() as session:
        projections = list(
            session.exec(
                select(NetworkGraphProjection).where(
                    col(NetworkGraphProjection.project_id) == project_id
                )
            )
        )
        for projection in projections:
            stats = ensure_geo_placement_current(session, projection=projection)
            if stats is not None:
                logger.info(
                    "re-applied placement for projection %s: %s placed nodes",
                    projection.id,
                    stats.placed_node_count,
                )
        session.commit()

        # Placement commits invalidate geographic artifacts independently of
        # graph materialization. Prepare the views here so the next visitor
        # does not have to start a second worker to rebuild them. Recheck even
        # unchanged placement so an interrupted artifact build can converge.
        for projection in projections:
            prewarm_network_graph_geo_world_artifact(
                session, projection=projection, commit=session.commit
            )


__all__ = ["fill_ground_elevations"]
