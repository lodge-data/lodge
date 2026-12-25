"""Shared runtime declaration for tabular mapping purge jobs."""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

from backend.core.runtime import RunKind
from backend.models.tables.tabular_ontology_purge import (
    MAPPING_PURGE_STATUSES,
    TabularOntologyMappingPurgeRun,
)


def _actor() -> Any:
    """The actor ``dispatch`` sends to and recovery reads pending offers of.

    Imported on use: the worker module imports back into this one.
    """

    from backend.workers.tabular_mapping_purge import run_tabular_mapping_purge_actor

    return run_tabular_mapping_purge_actor


def dispatch_mapping_purge_run(
    *,
    run_id: uuid.UUID,
    project_branch_id: uuid.UUID | None,
) -> None:
    """Offer a queued purge; the worker claims its execution lease."""

    _actor().send(
        str(run_id),
        str(project_branch_id) if project_branch_id is not None else None,
    )


MAPPING_PURGE_RUN_KIND = RunKind(
    name="tabular_mapping_purge",
    model=TabularOntologyMappingPurgeRun,
    statuses=MAPPING_PURGE_STATUSES,
    work_unit="step",
    lease_ttl=timedelta(minutes=5),
    heartbeat_interval=timedelta(seconds=60),
    reclaim_grace=timedelta(minutes=5),
    stall_after=timedelta(minutes=15),
    queued_stall_after=timedelta(minutes=5),
    dispatch_ttl=timedelta(minutes=2),
    max_duration=timedelta(hours=6),
    max_attempts=3,
    statement_timeout=timedelta(minutes=10),
    lock_timeout=timedelta(seconds=10),
    dispatch=dispatch_mapping_purge_run,
    offer_actor=_actor,
)


__all__ = ["MAPPING_PURGE_RUN_KIND", "dispatch_mapping_purge_run"]
