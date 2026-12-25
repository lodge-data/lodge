"""Dispatch bounded refreshes for registered ontology summary projections."""

from __future__ import annotations

from sqlmodel import Session


def run_scheduled_ontology_summary_projection_refresh(session: Session) -> int:
    """Queue one bounded, fair pass over the app-declared summary shapes that need work.

    A shape is queued only when its project branch's source revision differs
    from the one a worker last verified it at, or it has no verified revision;
    shapes still backing off after a failure are left alone.

    The registry is ordered by its last queue time. Enqueuing moves a shape to
    the back, so repeated scheduler ticks eventually inspect every registered
    shape without placing aggregation work on canonical write paths.
    """

    # Registry construction happens during worker startup while object-storage
    # and asset-graph modules are still initializing. Importing ontology at
    # module scope creates a real cycle, so load the projection primitive only
    # when this scheduled handler runs.
    from backend.modules.ontology.timeseries.summary_projection import (
        collect_idle_shapes,
        collect_unserved_shapes,
        due_summary_shapes,
        queue_summary_shape_refresh,
        registered_summary_shapes,
    )
    from backend.modules.ontology.timeseries.summary_window_projection import backfill_window_index

    # Retire shapes nobody reads or whose branch is gone before queueing, so
    # neither can occupy a job slot or keep serving state alive.
    collect_idle_shapes(session)
    descriptors = collect_unserved_shapes(session, registered_summary_shapes())
    backfill_window_index(descriptors)
    descriptors = due_summary_shapes(session, descriptors)
    return sum(1 for descriptor in descriptors if queue_summary_shape_refresh(descriptor))


__all__ = ["run_scheduled_ontology_summary_projection_refresh"]
