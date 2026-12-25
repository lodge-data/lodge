"""Repair fast reads through the cancellable materialization worker, preserving outputs."""

from __future__ import annotations

import uuid

from sqlmodel import Session

from backend.models.base import utcnow
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.projection.materialization_baseline import _as_utc
from backend.modules.ontology.projection.materialization_semantics import (
    relationship_semantics_current,
)
from backend.modules.ontology.timeseries.cache_completion import record_cache_completion
from backend.modules.ontology.timeseries.cache_write import rebuild_cache_for_mapping

CACHE_REPAIR_PARENT = "cache_repair_parent_run_id"


def can_repair_cache(
    parent: TabularOntologyMaterializationRun,
    *,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
) -> bool:
    return bool(
        (mapping.mapping_config or {}).get("aggregation") == "time_series"
        and parent.status == "completed"
        and relationship_semantics_current(parent.execution_options, mapping)
        and parent.failed_row_count == 0
        and not parent.failures
        and (
            parent.mapping_id,
            parent.datatable_id,
            parent.project_id,
            parent.tenant_id,
            parent.project_branch_id,
        )
        == (
            mapping.id,
            mapping.datatable_id,
            mapping.project_id,
            mapping.tenant_id,
            mapping.project_branch_id,
        )
        and (datatable.id, datatable.project_id, datatable.tenant_id)
        == (mapping.datatable_id, mapping.project_id, mapping.tenant_id)
        and datatable.archived_at is None
        and parent.source_transaction_id == datatable.live_transaction_id
        and parent.schema_fingerprint == mapping.schema_fingerprint
        and parent.completed_at is not None
        and _as_utc(parent.completed_at) >= _as_utc(mapping.updated_at)
        and _as_utc(parent.completed_at) >= _as_utc(datatable.updated_at)
    )


def cache_repair_baseline(session, run, *, mapping, datatable):
    if run is not None and run.status in ("failed", "cancelled"):
        parent_id = (run.execution_options or {}).get(CACHE_REPAIR_PARENT)
        if parent_id:
            run = session.get(TabularOntologyMaterializationRun, uuid.UUID(parent_id))
    if run is None or not can_repair_cache(run, mapping=mapping, datatable=datatable):
        raise ValueError("Fast-read repair requires unchanged, complete materialized outputs")
    return run


def cache_output_parent(session: Session, run: TabularOntologyMaterializationRun):
    fields = (
        "mapping_id",
        "datatable_id",
        "project_id",
        "tenant_id",
        "project_branch_id",
        "source_transaction_id",
        "schema_fingerprint",
    )
    seen = set()
    while True:
        if run.id in seen:
            raise ValueError("Repair output parent cycle")
        seen.add(run.id)
        options = run.execution_options or {}
        parent_id = options.get(CACHE_REPAIR_PARENT) or options.get("output_parent_run_id")
        if parent_id is None:
            return run
        parent = session.get(TabularOntologyMaterializationRun, uuid.UUID(parent_id))
        if parent is None or any(getattr(parent, field) != getattr(run, field) for field in fields):
            raise ValueError("Cache repair output parent is outside the run scope")
        run = parent


def repair_materialization_cache(
    session: Session,
    *,
    run,
    mapping,
    datatable,
    phase_checkpoint,
    progress_callback,
    terminal_state,
) -> TabularOntologyMaterializationRun:
    """Only a certified, unchanged completed parent can bypass entity materialization."""
    parent_id = uuid.UUID(run.execution_options[CACHE_REPAIR_PARENT])
    parent = session.get(TabularOntologyMaterializationRun, parent_id)
    if parent is None or not can_repair_cache(parent, mapping=mapping, datatable=datatable):
        raise ValueError("Cache repair requires unchanged, complete materialized outputs")
    if (
        run.mapping_id,
        run.project_id,
        run.tenant_id,
        run.project_branch_id,
        run.datatable_id,
        run.source_transaction_id,
        run.schema_fingerprint,
    ) != (
        parent.mapping_id,
        parent.project_id,
        parent.tenant_id,
        parent.project_branch_id,
        parent.datatable_id,
        parent.source_transaction_id,
        parent.schema_fingerprint,
    ):
        raise ValueError("Cache repair run does not match its parent inputs")
    if phase_checkpoint is None or terminal_state is None:
        raise ValueError("Cache repairs require a leased materialization worker")
    phase_checkpoint()
    result = rebuild_cache_for_mapping(
        session,
        mapping_id=mapping.id,
        tenant_id=run.tenant_id,
        now=utcnow(),
        checkpoint=lambda *_: phase_checkpoint(),
        progress=progress_callback,
    )
    record_cache_completion(session, mapping=mapping, run=run, result=result)
    # The original append-only run remains the provenance for entity writes.
    # This successor records only repair work and the outputs it now serves.
    for field in ("row_count", "entity_count", "relationship_count"):
        setattr(run, field, getattr(parent, field))
    run.rows_processed = run.rows_total = parent.row_count
    run.error = None
    session.add(run)
    terminal_state.record("completed")
    return run
