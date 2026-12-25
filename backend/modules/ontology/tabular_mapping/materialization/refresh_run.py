"""Execute a relationship-only refresh against the parent run's exact entities."""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session

from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.tabular_mapping.materialization.aggregate_relationships import (
    materialize_aggregate_relationship_rows,
)
from backend.modules.ontology.tabular_mapping.materialization.batching import (
    DEFAULT_ROW_WRITE_BATCH_SIZE,
    MaterializedRowBatchWriter,
)
from backend.modules.ontology.tabular_mapping.materialization.progress import (
    FencedSideWrite,
    PhaseCheckpoint,
    ProgressCallback,
    record_stage_timing,
    report_progress,
    start_stage,
)
from backend.modules.ontology.tabular_mapping.materialization.relationship_refresh import (
    RefreshPriorOutputs,
    finalize_relationship_refresh,
)
from backend.modules.ontology.tabular_mapping.materialization.row_source import RowSource
from backend.modules.ontology.tabular_mapping.materialization.run_scratch import RunScratch
from backend.modules.ontology.tabular_mapping.materialization.state import MaterializedRows

from . import terminal_state


def refresh_relationships(
    session: Session,
    *,
    parent: TabularOntologyMaterializationRun,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    run: TabularOntologyMaterializationRun,
    validation: Any,
    tenant_id: uuid.UUID | None,
    actor_id: uuid.UUID | None,
    relationship_rows: RowSource,
    existing_state: Any,
    relationship_contribution_ids: Any,
    resolved_relationship_mappings: Any,
    lineage_emitter: Any,
    property_provenance_emitter: Any,
    projection_run: Any,
    projection_envelope: Any,
    relationship_projection_envelope: Any,
    context: dict[str, Any],
    scratch: RunScratch | None,
    progress_callback: ProgressCallback | None,
    phase_checkpoint: PhaseCheckpoint | None,
    fenced_side_write: FencedSideWrite | None,
    stage_timings_sec: dict[str, float],
    deferred_terminal_state: terminal_state.MaterializationTerminalState | None,
) -> TabularOntologyMaterializationRun:
    """Every source row's relationships against the parent run's entities (relationship_refresh)."""

    prior_outputs = RefreshPriorOutputs(
        session,
        existing=existing_state.existing,
        project_id=mapping.project_id,
        tenant_id=tenant_id,
    )
    result = MaterializedRows(scratch=scratch, prior_outputs=prior_outputs)
    if result.relationship_ledger_mode == "bundled":
        # As in a full run that cannot compile rows: physical edges with
        # compact evidence, never a mixture with bundles.
        result.relationship_ledger_mode = "compact"
    batch_writer = MaterializedRowBatchWriter(
        session=session,
        mapping=mapping,
        datatable=datatable,
        run=run,
        validation=validation,
        tenant_id=tenant_id,
        actor_id=actor_id,
        projection_envelope=projection_envelope,
        relationship_projection_envelope=relationship_projection_envelope,
        property_provenance_emitter=property_provenance_emitter,
        stage_timings_sec=stage_timings_sec,
        rows_total=relationship_rows.count,
        progress_callback=progress_callback,
        phase_checkpoint=phase_checkpoint,
        fenced_side_write=fenced_side_write,
        cursor_recorder=None,
        lineage_emitter=lineage_emitter,
        defer_entity_lineage=False,
        set_based_property_provenance=False,
        scratch=scratch,
        affected_scope=None,
    )
    report_progress(progress_callback, "projecting_relationships", 0, relationship_rows.count)
    stage_started = start_stage()
    materialize_aggregate_relationship_rows(
        session,
        rows=relationship_rows,
        mapping=mapping,
        datatable=datatable,
        run=run,
        validation=validation,
        tenant_id=tenant_id,
        actor_id=actor_id,
        lineage_emitter=lineage_emitter,
        projection_envelope=projection_envelope,
        relationship_projection_envelope=relationship_projection_envelope,
        existing=existing_state.existing,
        existing_entities_by_id=existing_state.existing_entities_by_id,
        relationship_cache=existing_state.relationship_cache,
        relationship_contribution_ids=relationship_contribution_ids,
        resolved_relationship_mappings=resolved_relationship_mappings,
        result=result,
        progress_callback=progress_callback,
        write_batch_size=DEFAULT_ROW_WRITE_BATCH_SIZE,
        drain_batch=batch_writer.drain,
    )
    batch_writer.drain(result)
    record_stage_timing(
        stage_timings_sec, "refresh_relationships", stage_started, items=result.row_count
    )
    return finalize_relationship_refresh(
        session,
        mapping=mapping,
        datatable=datatable,
        run=run,
        parent=parent,
        validation=validation,
        tenant_id=tenant_id,
        actor_id=actor_id,
        row_result=result,
        projection_run=projection_run,
        relationship_projection_envelope=relationship_projection_envelope,
        context=context,
        lineage_emitter=lineage_emitter,
        progress_callback=progress_callback,
        phase_checkpoint=phase_checkpoint,
        stage_timings_sec=stage_timings_sec,
        deferred_terminal_state=deferred_terminal_state,
    )
