"""Pause and resume automatic re-runs of one tabular ontology mapping.

Automatic runs come from the freshness sweep, from source syncs (the
``tabular_ontology`` asset), from pipeline steps, and from the worker's
automatic repair after a failure. Each one takes the shared materialization
slot, so a mapping that keeps failing with a transient error can hold the
queue for every other mapping. Pausing stops all of them for this mapping
and cancels the automatic runs already queued; a manual materialization
still runs. Retirement is the permanent alternative: a paused mapping stays
active, keeps its outputs and keeps answering relationship lookups.

The gate itself is ``require_automatic_refresh_allowed``, which every
non-manual enqueue passes through.
"""

from __future__ import annotations

import uuid

from sqlmodel import Session

from backend.models.base import utcnow
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.assets import AssetKind
from backend.modules.events.bus import build_domain_event, publish_and_persist
from backend.modules.ontology.projection.materialization_run_cancellation import (
    cancel_queued_automatic_runs,
    lock_mapping_admission,
)
from backend.modules.project_branches.copy_on_write import ensure_working_copy

PAUSED_VERB = "ontology.tabular.mapping.automatic_refresh_paused"
RESUMED_VERB = "ontology.tabular.mapping.automatic_refresh_resumed"
_PAUSE_CANCELLATION_REASON = (
    "cancelled before it started: an operator paused automatic materialization of this mapping"
)


class MappingRefreshPauseError(ValueError):
    """Only an active mapping has automatic refresh to pause or resume."""


def set_automatic_refresh_paused(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
    tenant_id: uuid.UUID | None,
    actor_id: uuid.UUID | None,
    paused: bool,
) -> TabularOntologyMapping:
    """Pause or resume automatic refresh and return the row that carries it.

    Repeating a request that is already in effect returns the mapping
    unchanged and records nothing. Inside a project branch a Main-owned
    mapping is forked first, as retirement does, so the pause is a branch
    change that merge promotes while Main keeps its own setting.
    """

    if mapping.status != "active":
        raise MappingRefreshPauseError(
            f"Mapping {mapping.name!r} is {mapping.status}; only an active mapping "
            "refreshes automatically."
        )
    if (mapping.automatic_refresh_paused_at is not None) == paused:
        return mapping
    mapping = ensure_working_copy(
        session,
        mapping,
        resource_kind=AssetKind.TABULAR_ONTOLOGY_MAPPING.value,
        display_name=mapping.name,
        actor_id=actor_id,
    )
    # The admission lock every enqueue takes. Holding it, no automatic run can
    # be mid-insert while the queued runs are cancelled below, and an enqueue
    # that waited on it re-reads the pause before it queues anything.
    lock_mapping_admission(session, mapping.id)
    session.refresh(mapping, with_for_update=True)
    if (mapping.automatic_refresh_paused_at is not None) == paused:
        return mapping
    mapping.automatic_refresh_paused_at = utcnow() if paused else None
    mapping.automatic_refresh_paused_by = actor_id if paused else None
    session.add(mapping)
    session.flush()
    cancelled = (
        cancel_queued_automatic_runs(session, mapping=mapping, reason=_PAUSE_CANCELLATION_REASON)
        if paused
        else []
    )
    publish_and_persist(
        session,
        build_domain_event(
            tenant_id=tenant_id,
            actor_id=actor_id,
            verb=PAUSED_VERB if paused else RESUMED_VERB,
            asset_kind=AssetKind.DATATABLE.value,
            asset_id=mapping.datatable_id,
            project_id=mapping.project_id,
            payload={
                "mapping_id": str(mapping.id),
                "datatable_id": str(mapping.datatable_id),
                "mapping_name": mapping.name,
                "cancelled_run_ids": [str(run_id) for run_id in cancelled],
            },
        ),
    )
    return mapping


__all__ = [
    "MappingRefreshPauseError",
    "PAUSED_VERB",
    "RESUMED_VERB",
    "set_automatic_refresh_paused",
]
