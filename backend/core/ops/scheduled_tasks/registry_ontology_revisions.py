"""Periodic tasks that keep entity graph revisions servable."""

from __future__ import annotations

from backend.core.ops.scheduled_tasks.base import PeriodicTask


def ontology_revision_tasks() -> list[PeriodicTask]:
    """Build the entity graph revision periodic tasks."""
    from backend.core.ops.tasks.ontology.effective_membership_certification import (
        run_scheduled_effective_membership_certification,
    )

    return [
        PeriodicTask(
            name="effective_membership_certification_10m",
            description=(
                "Request a worker job to persist the effective membership set of "
                "every active graph revision that has none, so reads stop walking "
                "the revision chain"
            ),
            cron="*/10 * * * *",
            handler=run_scheduled_effective_membership_certification,
        ),
    ]


__all__ = ["ontology_revision_tasks"]
