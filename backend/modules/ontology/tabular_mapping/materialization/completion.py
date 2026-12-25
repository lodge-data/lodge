"""Projection and event completion for tabular materialization runs."""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session

from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.entity_profiles.service import EntityProfileMaterializationSummary
from backend.modules.ontology.identity_resolution.runs.automatic_runs import (
    ResolutionRequestOutcome,
    mapping_resolution_entity_type,
    request_resolution_after_materialization,
)
from backend.modules.ontology.identity_resolution.source_contracts.source_contract_store import (
    ensure_source_defined_resolution_contract_for_mapping,
)
from backend.modules.ontology.inferred_relationships.projectors import (
    InferredRelationshipProjectionSummary,
)
from backend.modules.ontology.projection.contract import (
    complete_projection_run,
    mark_projection_stage,
)
from backend.modules.ontology.projection_registry.deterministic_relationships import (
    TABULAR_RELATIONSHIP_JOIN_PROJECTOR_KEY,
)
from backend.modules.ontology.semantic_fact_lift.projector import (
    SemanticFactLiftProjectionSummary,
)
from backend.modules.ontology.tabular_mapping.materialization.cleanup import (
    StaleCleanupSummary,
)
from backend.modules.ontology.tabular_mapping.materialization.completion_events import (
    _record_materialization_outputs,
)
from backend.modules.ontology.tabular_mapping.materialization.progress import (
    ProgressCallback,
    record_stage_timing,
    report_progress,
    stage_timings_payload,
    start_stage,
)
from backend.modules.ontology.tabular_mapping.materialization.terminal_state import (
    MaterializationTerminalState,
)
from backend.modules.ontology.tabular_mapping.materialization.verification import (
    materialization_verification_basis,
)


def complete_tabular_materialization(
    session: Session,
    *,
    run: TabularOntologyMaterializationRun,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    tenant_id: uuid.UUID | None,
    actor_id: uuid.UUID | None,
    projection_run: Any,
    relationship_projection_envelope: Any,
    relationship_projection_enabled: bool,
    profile_consolidation_deferred: bool,
    profile_summary: EntityProfileMaterializationSummary,
    inference_summary: InferredRelationshipProjectionSummary,
    semantic_fact_lift_summary: SemanticFactLiftProjectionSummary,
    cleanup_summary: StaleCleanupSummary,
    materialization_context: dict[str, Any],
    lineage_emitter: Any,
    row_count: int,
    entity_count: int,
    relationship_count: int,
    identifier_claim_count: int,
    failure_count: int,
    failures: list[dict[str, Any]],
    unresolved_target_count: int,
    unresolved_target_samples: list[dict[str, Any]],
    projection_skipped_stages: dict[str, str],
    changed_entity_count: int,
    stage_timings_sec: dict[str, float] | None = None,
    deferred_terminal_state: MaterializationTerminalState | None = None,
    progress_callback: ProgressCallback | None = None,
    profile_consolidation_reason: str | None = None,
) -> TabularOntologyMaterializationRun:
    """Close the projection and record outputs for one materialization.

    ``changed_entity_count`` is how many entities this run created or changed;
    a positive count requests an entity-resolution run for the mapping's type.
    """
    if stage_timings_sec is None:
        stage_timings_sec = {}
    completion_started = start_stage()
    terminal_status = "completed" if failure_count == 0 else "completed_with_errors"
    from backend.models.base import utcnow

    if deferred_terminal_state is None and run.lease_token is not None:
        raise ValueError("claimed materializations require deferred terminal state")
    report_progress(progress_callback, "completion.source_resolution_contract", 0, 1)
    stage_started = start_stage()
    source_defined_contract = ensure_source_defined_resolution_contract_for_mapping(
        session,
        mapping=mapping,
        tenant_id=tenant_id,
        actor_id=actor_id,
    )
    # After the contract sync, so a contract that sync just created is in
    # force. The phase checkpoint after this stage commits the request.
    resolution_request = request_resolution_after_materialization(
        session,
        tenant_id=tenant_id,
        project_id=mapping.project_id,
        entity_type_name=mapping_resolution_entity_type(mapping.mapping_config),
        changed_entity_count=changed_entity_count,
        actor_id=actor_id,
        materialization_run_id=run.id,
        mapping_id=mapping.id,
    )
    record_stage_timing(
        stage_timings_sec,
        "completion.source_resolution_contract",
        stage_started,
        items=1,
    )
    report_progress(progress_callback, "completion.source_resolution_contract", 1, 1)
    report_progress(progress_callback, "completion.mark_projection_stages", 0, 8)
    stage_started = start_stage()
    _mark_projection_stages(
        session,
        projection_run=projection_run,
        relationship_projection_envelope=relationship_projection_envelope,
        relationship_projection_enabled=relationship_projection_enabled,
        profile_consolidation_deferred=profile_consolidation_deferred,
        profile_summary=profile_summary,
        inference_summary=inference_summary,
        semantic_fact_lift_summary=semantic_fact_lift_summary,
        cleanup_summary=cleanup_summary,
        row_count=row_count,
        entity_count=entity_count,
        relationship_count=relationship_count,
        identifier_claim_count=identifier_claim_count,
        failure_count=failure_count,
        unresolved_target_count=unresolved_target_count,
        unresolved_target_samples=unresolved_target_samples,
        projection_skipped_stages=projection_skipped_stages,
        resolution_request=resolution_request,
        profile_consolidation_reason=profile_consolidation_reason,
    )
    record_stage_timing(
        stage_timings_sec,
        "completion.mark_projection_stages",
        stage_started,
        items=8,
    )
    report_progress(progress_callback, "completion.mark_projection_stages", 8, 8)
    report_progress(progress_callback, "completion.flush_projection", 0, 1)
    stage_started = start_stage()
    complete_projection_run(
        session,
        projection_run,
        metadata={
            "verification_basis": materialization_verification_basis(
                run, failure_count=failure_count
            ),
            "tabular_materialization_run_status": terminal_status,
            "entity_count": entity_count,
            "relationship_count": relationship_count,
            "semantic_fact_lift_relationship_count": semantic_fact_lift_summary.relationships,
            "semantic_fact_lift_summary": semantic_fact_lift_summary.as_metadata(),
            "identifier_claim_count": identifier_claim_count,
            "inferred_relationship_proposals_created": inference_summary.proposals_created,
            "inferred_relationship_auto_accepted": inference_summary.auto_accepted,
            "failed_row_count": failure_count,
            "unresolved_relationship_target_count": unresolved_target_count,
            "source_defined_resolution_contract_id": (
                str(source_defined_contract.id) if source_defined_contract is not None else None
            ),
            "tabular_materialization_stage_timings_sec": dict(stage_timings_sec),
        },
    )
    session.flush()
    record_stage_timing(stage_timings_sec, "completion.flush_projection", stage_started, items=1)
    report_progress(progress_callback, "completion.flush_projection", 1, 1)
    report_progress(progress_callback, "completion.record_outputs", 0, 1)
    stage_started = start_stage()
    materialization = _record_materialization_outputs(
        session,
        run=run,
        mapping=mapping,
        datatable=datatable,
        tenant_id=tenant_id,
        actor_id=actor_id,
        projection_run=projection_run,
        materialization_context=materialization_context,
        lineage_emitter=lineage_emitter,
        row_count=row_count,
        entity_count=entity_count,
        relationship_count=relationship_count,
        failure_count=failure_count,
        materialization_status=terminal_status,
    )
    record_stage_timing(
        stage_timings_sec,
        "completion.record_outputs",
        stage_started,
        items=row_count,
    )
    report_progress(progress_callback, "completion.record_outputs", 1, 1)
    projection_run.metadata_json = {
        **(projection_run.metadata_json or {}),
        "output_materialization_id": str(materialization.id),
    }
    session.add(projection_run)
    report_progress(progress_callback, "completion.flush_output_link", 0, 1)
    stage_started = start_stage()
    session.flush()
    record_stage_timing(stage_timings_sec, "completion.flush_output_link", stage_started, items=1)
    report_progress(progress_callback, "completion.flush_output_link", 1, 1)
    record_stage_timing(stage_timings_sec, "completion", completion_started, items=row_count)
    run.row_count = row_count
    run.entity_count = entity_count
    run.relationship_count = relationship_count
    run.failed_row_count = failure_count
    run.unresolved_target_count = unresolved_target_count
    run.failures = failures
    if deferred_terminal_state is None:
        # Synchronous callers own no shared-runtime lease and retain the
        # historical in-transaction terminalization path.
        run.status = terminal_status
        run.completed_at = utcnow()
        run.stage = terminal_status
        run.rows_processed = row_count
        run.rows_total = row_count
        run.error = None
    else:
        deferred_terminal_state.record(terminal_status)
    session.add(run)
    run.execution_options = {
        **(run.execution_options or {}),
        "stage_timings": stage_timings_payload(stage_timings_sec),
    }
    session.add(run)
    return run


def _mark_projection_stages(
    session: Session,
    *,
    projection_run: Any,
    relationship_projection_envelope: Any,
    relationship_projection_enabled: bool,
    profile_consolidation_deferred: bool,
    profile_summary: EntityProfileMaterializationSummary,
    inference_summary: InferredRelationshipProjectionSummary,
    semantic_fact_lift_summary: SemanticFactLiftProjectionSummary,
    cleanup_summary: StaleCleanupSummary,
    row_count: int,
    entity_count: int,
    relationship_count: int,
    identifier_claim_count: int,
    failure_count: int,
    unresolved_target_count: int,
    unresolved_target_samples: list[dict[str, Any]],
    projection_skipped_stages: dict[str, str],
    resolution_request: ResolutionRequestOutcome,
    profile_consolidation_reason: str | None = None,
) -> None:
    mark_projection_stage(
        session,
        projection_run,
        stage="entity_projection",
        status="completed",
        details={
            "entities": entity_count,
            "rows": row_count,
            "identifier_claims": identifier_claim_count,
            "failures": failure_count,
        },
    )
    mark_projection_stage(
        session,
        projection_run,
        stage="entity_resolution",
        status=resolution_request.stage_status,
        details=resolution_request.details,
    )
    mark_projection_stage(
        session,
        projection_run,
        stage="profile_consolidation",
        status="skipped" if profile_consolidation_deferred else "completed",
        details={
            **(
                {"reason": profile_consolidation_reason or "deferred by tabular mapping contract"}
                if profile_consolidation_deferred
                else {}
            ),
            "profiles_materialized": profile_summary.profiles_materialized,
            "profiles_refreshed": profile_summary.profiles_refreshed,
            "profiles_reused": profile_summary.profiles_reused,
            "missing_entities": profile_summary.missing_entities,
        },
    )
    mark_projection_stage(
        session,
        projection_run,
        stage="deterministic_relationship_projection",
        status="completed" if relationship_projection_enabled else "skipped",
        details={
            "relationships": relationship_count,
            "direct_relationships": relationship_count - semantic_fact_lift_summary.relationships,
            "semantic_fact_lift_relationships": semantic_fact_lift_summary.relationships,
            "semantic_fact_lift_skipped_missing_role": (
                semantic_fact_lift_summary.skipped_missing_role
            ),
            "semantic_fact_lift_skipped_missing_endpoint": (
                semantic_fact_lift_summary.skipped_missing_endpoint
            ),
            "semantic_fact_lift_skipped_self_relationship": (
                semantic_fact_lift_summary.skipped_self_relationship
            ),
            "unresolved_targets": unresolved_target_count,
            "unresolved_target_samples": unresolved_target_samples,
            "projector_key": TABULAR_RELATIONSHIP_JOIN_PROJECTOR_KEY,
            "projector_id": relationship_projection_envelope.projector_id,
            "write_scope": relationship_projection_envelope.write_scope,
            **(
                {}
                if relationship_projection_enabled
                else {"reason": "relationships disabled by ontology contract"}
            ),
        },
    )
    mark_projection_stage(
        session,
        projection_run,
        stage="inferred_relationship_projection",
        status=inference_summary.stage_status,
        details=inference_summary.stage_details(),
    )
    mark_projection_stage(
        session,
        projection_run,
        stage="review_decisions",
        status="completed",
        details={
            "proposals_created": inference_summary.proposals_created,
            "proposals_refreshed": inference_summary.proposals_refreshed,
            "proposals_suppressed": inference_summary.proposals_suppressed,
            "needs_review": inference_summary.needs_review,
            "auto_accepted": inference_summary.auto_accepted,
            "accepted_without_review": relationship_count,
            "manual_assertions": 0,
        },
    )
    mark_projection_stage(
        session,
        projection_run,
        stage="graph_writes",
        status="completed",
        details={
            "entities": entity_count,
            "relationships": relationship_count + inference_summary.auto_accepted,
            "deterministic_relationships": relationship_count,
            "semantic_fact_lift_relationships": semantic_fact_lift_summary.relationships,
            "auto_accepted_inferred_relationships": inference_summary.auto_accepted,
            "failed_rows": failure_count,
        },
    )
    mark_projection_stage(
        session,
        projection_run,
        stage="stale_cleanup",
        status="completed",
        details={
            "stale_entity_keys": cleanup_summary.stale_entity_key_count,
            "stale_orphan_entities": cleanup_summary.stale_orphan_entity_count,
            "stale_type_mismatched_entities": (cleanup_summary.stale_type_mismatched_entity_count),
            "stale_relationship_contributions": (
                cleanup_summary.stale_relationship_contribution_count
                + semantic_fact_lift_summary.stale_relationship_contribution_count
            ),
            "stale_relationship_edges": (
                cleanup_summary.stale_relationship_edge_count
                + semantic_fact_lift_summary.stale_relationship_edge_count
            ),
            "stale_semantic_fact_lift_edges": (
                semantic_fact_lift_summary.stale_relationship_edge_count
            ),
            "semantic_fact_lift_scopes_cleaned": semantic_fact_lift_summary.scopes_cleaned,
            "predecessor_mapping_ids": [
                str(item) for item in cleanup_summary.predecessor_mapping_ids
            ],
            "predecessor_relationship_mapping_ids": [
                str(item) for item in cleanup_summary.predecessor_relationship_mapping_ids
            ],
        },
    )
    for skipped_stage, reason in projection_skipped_stages.items():
        mark_projection_stage(
            session,
            projection_run,
            stage=skipped_stage,
            status="skipped",
            details={"reason": reason},
        )


def materialize_tabular_entity_profiles(
    session: Session,
    *,
    materialized_entity_ids: Any,
    actor_id: uuid.UUID | None,
    deferred: bool,
    profile_materializer: Any,
    large_run: bool = False,
    stage_recorder: Any = None,
    stage_timer: Any = None,
) -> EntityProfileMaterializationSummary:
    if deferred:
        return EntityProfileMaterializationSummary(
            profiles_materialized=0,
            profiles_refreshed=0,
            profiles_reused=0,
            missing_entities=0,
        )
    return profile_materializer(
        session,
        materialized_entity_ids,
        actor_id=actor_id,
        generate_llm_summaries=False,
        large_run=large_run,
        stage_recorder=stage_recorder,
        stage_timer=stage_timer,
    )
