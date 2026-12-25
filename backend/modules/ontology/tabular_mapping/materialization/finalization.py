"""Post-row cleanup, derived views, and terminal materialization transition."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Mapping
from typing import Any

from sqlmodel import Session

from backend.core.ontology.provenance.properties import delete_stale_tabular_property_provenance
from backend.models.assets.edges import EmitterEnvelope
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.inferred_relationships.projectors import (
    InferredRelationshipProjectionSummary,
    run_inferred_relationship_projection_stage,
)
from backend.modules.ontology.read_models.maintenance import maintain_tabular_read_model
from backend.modules.ontology.semantic_fact_lift.projector import project_semantic_fact_lifts
from backend.modules.ontology.tabular_mapping.common import MappingValidation
from backend.modules.ontology.tabular_mapping.identifiers.observation_cleanup import (
    revoke_unobserved_identifier_claims,
)
from backend.modules.ontology.tabular_mapping.identifiers.superseded_claims import (
    revoke_source_defined_claims_from_superseded_mappings,
)
from backend.modules.ontology.tabular_mapping.materialization.affected_scope import AffectedRowScope
from backend.modules.ontology.tabular_mapping.materialization.cleanup import (
    cleanup_stale_materialized_outputs,
)
from backend.modules.ontology.tabular_mapping.materialization.completion import (
    complete_tabular_materialization,
)
from backend.modules.ontology.tabular_mapping.materialization.existing_contributions import (
    ExistingContributionCache,
)
from backend.modules.ontology.tabular_mapping.materialization.postprocessing import (
    finalize_materialized_entity_views,
    index_materialized_entity_properties,
)
from backend.modules.ontology.tabular_mapping.materialization.prepared_resume import (
    clear_preparation_cursor,
)
from backend.modules.ontology.tabular_mapping.materialization.progress import (
    PhaseCheckpoint,
    ProgressCallback,
    record_nested_stage_timings,
    record_stage_timing,
    report_progress,
    start_stage,
)
from backend.modules.ontology.tabular_mapping.materialization.resume import clear_run_cursor
from backend.modules.ontology.tabular_mapping.materialization.row_source import RowSource
from backend.modules.ontology.tabular_mapping.materialization.state import MaterializedRows
from backend.modules.ontology.tabular_mapping.materialization.terminal_state import (
    MaterializationTerminalState,
)


def finalize_materialization_run(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    run: TabularOntologyMaterializationRun,
    validation: MappingValidation,
    tenant_id: uuid.UUID | None,
    actor_id: uuid.UUID | None,
    profile_materializer: Any,
    rows: RowSource,
    row_result: MaterializedRows,
    existing: ExistingContributionCache,
    datatable_had_prior_tabular_contributions: bool,
    projection_run: Any,
    projection_envelope: Any,
    relationship_projection_envelope: Any,
    relationship_projection_enabled: bool,
    include_inferred_relationships: bool,
    context: dict[str, Any],
    lineage_emitter: EmitterEnvelope,
    projection_skipped_stages: Mapping[str, str] | None,
    progress_callback: ProgressCallback | None,
    phase_checkpoint: PhaseCheckpoint | None,
    stage_timings_sec: dict[str, float],
    materialization_started: float,
    deferred_terminal_state: MaterializationTerminalState | None,
    persist_stage_timings: Callable[[], None] | None = None,
    affected_scope: AffectedRowScope | None = None,
    finalize_published_outputs: Callable[[], None] | None = None,
) -> TabularOntologyMaterializationRun:
    # Announce post-drain work so the run and SQL connection report the actual
    # cleanup/derived stage instead of remaining at ``persisting_entities``.
    report_progress(progress_callback, "stale_cleanup", 0, row_result.entity_count)
    stage_started = start_stage()

    def cleanup_checkpoint() -> None:
        if persist_stage_timings is not None:
            persist_stage_timings()
        if phase_checkpoint is not None:
            phase_checkpoint()

    if affected_scope is not None and row_result.failure_count == 0:
        revoke_unobserved_identifier_claims(
            session,
            mapping=mapping,
            affected_scope=affected_scope,
            rows=row_result,
            checkpoint=cleanup_checkpoint if phase_checkpoint is not None else None,
        )
    cleanup_summary = cleanup_stale_materialized_outputs(
        session,
        mapping=mapping,
        datatable=datatable,
        validation=validation,
        tenant_id=tenant_id,
        datatable_had_prior_tabular_contributions=datatable_had_prior_tabular_contributions,
        existing=existing,
        row_result=row_result,
        relationship_ledger_mode=row_result.relationship_ledger_mode,
        relationship_projection_envelope=relationship_projection_envelope,
        run=run,
        progress_callback=progress_callback,
        phase_checkpoint=cleanup_checkpoint if phase_checkpoint is not None else None,
        stage_timings_sink=stage_timings_sec,
        affected_scope=affected_scope,
    )
    record_stage_timing(
        stage_timings_sec, "stale_cleanup", stage_started, items=row_result.entity_count
    )
    record_nested_stage_timings(
        stage_timings_sec, "stale_cleanup", cleanup_summary.stage_timings_sec, accumulate=False
    )
    _publish_stage(
        progress_callback,
        "stale_cleanup",
        row_result.entity_count,
        row_result.entity_count,
        persist_stage_timings,
        phase_checkpoint,
    )
    if row_result.failure_count == 0 and affected_scope is None:
        report_progress(progress_callback, "identifier_claim_cleanup", 0, None)
        stage_started = start_stage()
        revoked_claims = revoke_source_defined_claims_from_superseded_mappings(
            session,
            tenant_id=tenant_id,
            project_id=mapping.project_id,
            datatable_id=datatable.id,
            current_mapping_id=mapping.id,
            entity_type_name=validation.entity_type,
            checkpoint=phase_checkpoint,
            progress_callback=progress_callback,
        )
        revoked_claims += revoke_unobserved_identifier_claims(
            session,
            mapping=mapping,
            rows=row_result,
            checkpoint=cleanup_checkpoint,
            progress_callback=progress_callback,
        )
        record_stage_timing(
            stage_timings_sec,
            "identifier_claim_cleanup",
            stage_started,
            items=revoked_claims,
        )
        _publish_stage(
            progress_callback,
            "identifier_claim_cleanup",
            revoked_claims,
            revoked_claims,
            persist_stage_timings,
            phase_checkpoint,
        )
    report_progress(progress_callback, "property_provenance_cleanup", 0, None)
    stage_started = start_stage()
    deleted_property_provenance = delete_stale_tabular_property_provenance(
        session,
        mapping_id=mapping.id,
        materialization_run_id=run.id,
        predecessor_mapping_ids=cleanup_summary.predecessor_mapping_ids,
        tenant_id=tenant_id,
        current_projection_run_id=projection_envelope.run_id,
        affected_scope=affected_scope,
        checkpoint=phase_checkpoint,
        progress_callback=progress_callback,
    )
    record_stage_timing(
        stage_timings_sec,
        "property_provenance_cleanup",
        stage_started,
        items=deleted_property_provenance,
    )
    _publish_stage(
        progress_callback,
        "property_provenance_cleanup",
        deleted_property_provenance,
        deleted_property_provenance,
        persist_stage_timings,
        phase_checkpoint,
    )
    if phase_checkpoint is not None:
        stage_started = start_stage()
        phase_checkpoint()
        record_stage_timing(
            stage_timings_sec,
            "phase_commit.cleanup_provenance",
            stage_started,
            items=row_result.entity_count,
        )
    stage_started = start_stage()
    report_progress(progress_callback, "semantic_fact_lift", 0, None)
    semantic_fact_lift_summary = project_semantic_fact_lifts(
        session,
        mapping=mapping,
        tenant_id=tenant_id,
        relationship_projection_envelope=relationship_projection_envelope,
        fact_entity_ids=(
            entity_id
            for window in row_result.entity_id_windows(5_000, distinct=True)
            for entity_id in window
        ),
        specs=validation.semantic_fact_lifts if relationship_projection_enabled else [],
        predecessor_mapping_ids=cleanup_summary.predecessor_relationship_mapping_ids,
        maintain_read_model=False,
    )
    record_stage_timing(
        stage_timings_sec,
        "semantic_fact_lift",
        stage_started,
        items=semantic_fact_lift_summary.relationships,
    )
    _publish_stage(
        progress_callback,
        "semantic_fact_lift",
        semantic_fact_lift_summary.relationships,
        semantic_fact_lift_summary.relationships,
        persist_stage_timings,
        phase_checkpoint,
    )
    deterministic_relationship_count = (
        row_result.relationship_count + semantic_fact_lift_summary.relationships
    )
    report_progress(progress_callback, "entity_profiles", 0, row_result.entity_count)
    profile_summary = finalize_materialized_entity_views(
        session,
        mapping=mapping,
        validation=validation,
        tenant_id=tenant_id,
        row_result=row_result,
        run=run,
        actor_id=actor_id,
        profile_materializer=profile_materializer,
        progress_callback=progress_callback,
        stage_timings_sec=stage_timings_sec,
        phase_checkpoint=phase_checkpoint,
        persist_stage_timings=persist_stage_timings,
    )
    _publish_stage(
        progress_callback,
        "entity_profiles",
        row_result.entity_count,
        row_result.entity_count,
        persist_stage_timings,
        phase_checkpoint,
    )
    report_progress(progress_callback, "inferred_relationships", 0, None)
    stage_started = start_stage()
    inference_summary = (
        run_inferred_relationship_projection_stage(
            session,
            tenant_id=tenant_id,
            project_id=mapping.project_id,
            projection_run=projection_run,
            actor_id=actor_id,
        )
        if relationship_projection_enabled and include_inferred_relationships
        else InferredRelationshipProjectionSummary(
            skipped_reason=(
                "relationships disabled by ontology contract"
                if not relationship_projection_enabled
                else "inferred relationship projection was not requested"
            ),
        )
    )
    record_stage_timing(
        stage_timings_sec,
        "inferred_relationships",
        stage_started,
        items=(
            inference_summary.proposals_created
            + inference_summary.proposals_refreshed
            + inference_summary.auto_accepted
        ),
    )
    _publish_stage(
        progress_callback,
        "inferred_relationships",
        1,
        1,
        persist_stage_timings,
        phase_checkpoint,
    )
    stage_started = start_stage()
    report_progress(progress_callback, "relationship_read_model_maintenance", 0, None)
    maintain_tabular_read_model(
        session,
        row_result=row_result,
        cleanup_summary=cleanup_summary,
        semantic_fact_lift_summary=semantic_fact_lift_summary,
        inference_summary=inference_summary,
    )
    record_stage_timing(
        stage_timings_sec,
        "relationship_read_model_maintenance",
        stage_started,
        items=deterministic_relationship_count + inference_summary.auto_accepted,
    )
    _publish_stage(
        progress_callback,
        "relationship_read_model_maintenance",
        1,
        1,
        persist_stage_timings,
        phase_checkpoint,
    )
    property_index_entity_count = row_result.entity_count_for_scope("indexable")
    report_progress(
        progress_callback,
        "graph_ready_indexing_properties",
        0,
        property_index_entity_count,
    )
    if phase_checkpoint is not None:
        report_progress(progress_callback, "phase_commit.primary_graph", 0, None)
        stage_started = start_stage()
        phase_checkpoint()
        record_stage_timing(
            stage_timings_sec,
            "phase_commit.primary_graph",
            stage_started,
            items=row_result.entity_count + deterministic_relationship_count,
        )
        report_progress(progress_callback, "phase_commit.primary_graph", 1, 1)
        report_progress(progress_callback, "schedule_property_index", 0, 1)
        stage_started = start_stage()
        # The parent terminal fence publishes the child and certified ID ledger
        # together. A recovery sweep must never index an unfinished parent.
        run.execution_options = {
            **(run.execution_options or {}),
            "property_index_work_pending": {
                "rows_total": property_index_entity_count,
                "generation": str(row_result.scratch.generation) if row_result.scratch else None,
            },
        }
        session.add(run)
        record_stage_timing(
            stage_timings_sec,
            "schedule_property_index",
            stage_started,
            items=property_index_entity_count,
        )
        _publish_stage(
            progress_callback,
            "schedule_property_index",
            1,
            1,
            persist_stage_timings,
            phase_checkpoint,
        )
    else:
        for entity_id_window in row_result.entity_id_windows(50_000, "indexable", distinct=True):
            index_materialized_entity_properties(
                session,
                project_id=mapping.project_id,
                tenant_id=tenant_id,
                materialized_entity_ids=entity_id_window,
                new_entity_ids=row_result.new_entity_ids(entity_id_window),
                progress_callback=progress_callback,
                stage_timings_sec=stage_timings_sec,
            )
    if finalize_published_outputs is not None:
        finalize_published_outputs()
    report_progress(progress_callback, "completion", 0, None)
    record_stage_timing(
        stage_timings_sec, "total_before_completion", materialization_started, items=rows.count
    )
    completion_callback = _completion_progress_callback(
        progress_callback,
        persist_stage_timings,
        phase_checkpoint,
    )
    completed = complete_tabular_materialization(
        session,
        run=run,
        mapping=mapping,
        datatable=datatable,
        tenant_id=tenant_id,
        actor_id=actor_id,
        projection_run=projection_run,
        relationship_projection_envelope=relationship_projection_envelope,
        relationship_projection_enabled=relationship_projection_enabled,
        profile_consolidation_deferred=validation.profile_consolidation_mode == "deferred",
        profile_summary=profile_summary,
        inference_summary=inference_summary,
        semantic_fact_lift_summary=semantic_fact_lift_summary,
        cleanup_summary=cleanup_summary,
        materialization_context=context,
        lineage_emitter=lineage_emitter,
        row_count=row_result.row_count,
        entity_count=row_result.entity_count,
        relationship_count=deterministic_relationship_count,
        identifier_claim_count=row_result.identifier_claim_count,
        failure_count=row_result.failure_count,
        failures=row_result.failures,
        unresolved_target_count=row_result.unresolved_target_count(),
        unresolved_target_samples=row_result.unresolved_targets.samples,
        projection_skipped_stages=dict(projection_skipped_stages or {}),
        changed_entity_count=property_index_entity_count,
        stage_timings_sec=stage_timings_sec,
        deferred_terminal_state=deferred_terminal_state,
        progress_callback=completion_callback,
        profile_consolidation_reason=(
            (run.execution_options or {}).get("large_run_policy", {}).get("reason")
            if isinstance((run.execution_options or {}).get("large_run_policy"), dict)
            else None
        ),
    )
    # Never checkpoint these deletions. They commit with the fenced terminal
    # status, so a late interruption retains the complete reusable prefix.
    clear_run_cursor(session, run_id=run.id)
    clear_preparation_cursor(session, run_id=run.id)
    return completed


def _publish_stage(
    progress_callback: ProgressCallback | None,
    stage: str,
    rows_processed: int,
    rows_total: int,
    persist_stage_timings: Callable[[], None] | None,
    phase_checkpoint: PhaseCheckpoint | None,
) -> None:
    """Publish and fence a completed post-row stage before the next one."""

    report_progress(progress_callback, stage, rows_processed, rows_total)
    if persist_stage_timings is not None:
        persist_stage_timings()
    if phase_checkpoint is not None:
        phase_checkpoint()


def _completion_progress_callback(
    progress_callback: ProgressCallback | None,
    persist_stage_timings: Callable[[], None] | None,
    phase_checkpoint: PhaseCheckpoint | None,
) -> ProgressCallback | None:
    """Fence pre-event completion writes while retaining live progress.

    ``completion.record_outputs`` persists the terminal domain event.  From
    that point onward the worker must keep the transaction open until its
    lease row is locked and the run status plus graph enqueue are committed.
    Committing either terminal completion stage here would make an event for a
    run whose terminal lease check can still fail visible to consumers.
    """

    if persist_stage_timings is None and phase_checkpoint is None:
        return progress_callback

    def report_completion(
        stage: str,
        rows_processed: int | None,
        rows_total: int | None,
    ) -> None:
        report_progress(progress_callback, stage, rows_processed, rows_total)
        if rows_total is None or rows_processed != rows_total:
            return
        if stage in {
            "completion.flush_projection",
            "completion.record_outputs",
            "completion.flush_output_link",
        }:
            # Terminal telemetry lands with the worker's final fenced commit.
            # Writing the lifecycle row here would block independent progress.
            return
        if phase_checkpoint is not None:
            if persist_stage_timings is not None:
                persist_stage_timings()
            phase_checkpoint()

    return report_completion


__all__ = ["finalize_materialization_run"]
