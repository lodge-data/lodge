"""Policy runner for ontology projection triggers."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any, Mapping

from sqlmodel import Session

from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.assets import AssetKind
from backend.modules.ontology.projection.policy_runner import (
    CONTEXT_ONTOLOGY_CONTRACT_MODE,
    CONTEXT_ONTOLOGY_CONTRACT_STATUS,
    CONTEXT_POLICY_ID,
    CONTEXT_POLICY_MODE,
    CONTEXT_POLICY_STAGE_ORDER,
    CONTEXT_TRIGGER_KIND,
    DEFAULT_PROJECTION_STAGE_ORDER,
    PROJECTION_POLICY_DISABLED,
    PROJECTION_POLICY_EXPLICIT_CHECKPOINT,
    PROJECTION_POLICY_IMMEDIATE,
    PROJECTION_POLICY_MANUAL,
    PROJECTION_POLICY_MODES,
    PROJECTION_POLICY_TERMINAL_ONLY,
    PROJECTION_STAGE_DETERMINISTIC_RELATIONSHIPS,
    PROJECTION_STAGE_ENTITY,
    PROJECTION_STAGE_ENTITY_RESOLUTION,
    PROJECTION_STAGE_GRAPH_WRITES,
    PROJECTION_STAGE_INFERRED_RELATIONSHIPS,
    PROJECTION_STAGE_PROFILE,
    PROJECTION_STAGE_REVIEW,
    PROJECTION_STAGE_STALE_CLEANUP,
    PROJECTION_TRIGGER_EVENT,
    PROJECTION_TRIGGER_MANUAL,
    PROJECTION_TRIGGER_PIPELINE,
    PROJECTION_TRIGGER_SCHEDULED,
    ResolvedOntologyProjectionPolicy,
    default_projection_stage_statuses,
    normalize_projection_policy_mode,
    normalize_projection_stage_order,
    projection_request_for_document_entities_event,
    projection_requests_for_datatable_event,
    resolve_projection_policy,
    resolve_projection_policy_for_event,
)
from backend.modules.ontology.tabular_mapping import materialize_tabular_ontology_mapping
from backend.modules.ontology.tabular_mapping.materialization.progress import (
    FencedSideWrite,
    PhaseCheckpoint,
    StageTimings,
    activate_stage_sql_counter,
    record_stage_timing,
    start_stage,
)
from backend.modules.ontology.tabular_mapping.materialization.terminal_state import (
    MaterializationTerminalState,
)


def run_tabular_mapping_projection(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    tenant_id: uuid.UUID | None,
    actor_id: uuid.UUID | None,
    trigger_kind: str,
    policy: ResolvedOntologyProjectionPolicy | None = None,
    allow_stale_schema: bool = False,
    include_inferred_relationships: bool = True,
    materialization_context: Mapping[str, Any] | None = None,
    existing_run: TabularOntologyMaterializationRun | None = None,
    progress_callback: Callable[[str, int | None, int | None], None] | None = None,
    deferred_terminal_state: MaterializationTerminalState | None = None,
    phase_checkpoint: PhaseCheckpoint | None = None,
    fenced_side_write: FencedSideWrite | None = None,
    stage_timings_sec: StageTimings | None = None,
) -> TabularOntologyMaterializationRun:
    """Execute the current tabular projector through the projection policy runner."""

    from backend.modules.ontology.projection.materialization_run_cancellation import (
        BOUNDED_RECOVERY_OPTION,
    )

    # Stage 7 runs before the materializer's core initializes its run row.
    # Keep one cumulative object and one start boundary so policy, contract,
    # and context setup remain attributable in the final run payload.
    activate_stage_sql_counter()
    if stage_timings_sec is None:
        stage_timings_sec = StageTimings()
    materialization_started = start_stage()

    if policy is None:
        policy_stage_started = start_stage()
        policy_complete = False
        try:
            _report_pre_core(progress_callback, "pre_core.resolve_projection_policy", 0)
            policy = resolve_projection_policy(
                session,
                tenant_id=tenant_id,
                project_id=mapping.project_id,
                source_asset_kind=AssetKind.DATATABLE,
                source_asset_id=datatable.id,
                target_asset_key="tabular_ontology",
                fallback_mode=_fallback_mode_for_trigger(trigger_kind),
            )
            _report_pre_core(progress_callback, "pre_core.resolve_projection_policy", 1)
            policy_complete = True
        finally:
            record_stage_timing(
                stage_timings_sec,
                "pre_core.resolve_projection_policy",
                policy_stage_started,
                items=1 if policy_complete else 0,
            )

    context_stage_started = start_stage()
    context_complete = False
    try:
        _report_pre_core(progress_callback, "pre_core.context_setup", 1)
        context = dict(materialization_context or {})
        context.setdefault(CONTEXT_TRIGGER_KIND, trigger_kind)
        context.setdefault(CONTEXT_POLICY_ID, policy.policy_id)
        context.setdefault(CONTEXT_POLICY_MODE, policy.mode)
        context.setdefault(CONTEXT_POLICY_STAGE_ORDER, list(policy.stage_order))
        from backend.modules.ontology.asset_contracts.service import compile_ontology_contract

        context_complete = True
    finally:
        record_stage_timing(
            stage_timings_sec,
            "pre_core.context_setup",
            context_stage_started,
            items=1 if context_complete else 0,
        )

    contract_stage_started = start_stage()
    contract_complete = False
    try:
        _report_pre_core(progress_callback, "pre_core.compile_ontology_contract", 1)
        contract = compile_ontology_contract(
            session,
            project_id=mapping.project_id,
            source_asset_kind=AssetKind.DATATABLE,
            source_asset_id=datatable.id,
            target_asset_key=policy.target_asset_key,
            resolved_policy=policy if policy.resolved_by_policy_lookup else None,
        )
        context.setdefault(CONTEXT_ONTOLOGY_CONTRACT_MODE, contract.mode)
        context.setdefault(CONTEXT_ONTOLOGY_CONTRACT_STATUS, contract.status)
        _report_pre_core(progress_callback, "pre_core.compile_ontology_contract", 2)
        contract_complete = True
    finally:
        record_stage_timing(
            stage_timings_sec,
            "pre_core.compile_ontology_contract",
            contract_stage_started,
            items=1 if contract_complete else 0,
        )
    record_stage_timing(stage_timings_sec, "pre_core.total", materialization_started, items=1)
    from backend.modules.ontology.tabular_mapping.materialization.cache_repair import (
        CACHE_REPAIR_PARENT,
        repair_materialization_cache,
    )
    from backend.modules.ontology.tabular_mapping.output_repair_plan import REPAIR
    from backend.modules.ontology.tabular_mapping.output_repair_worker import repair_outputs

    if existing_run is not None and BOUNDED_RECOVERY_OPTION in (
        existing_run.execution_options or {}
    ):
        from backend.modules.ontology.tabular_mapping.bounded_recovery_worker import (
            recover_materialization,
        )

        return recover_materialization(
            session,
            run=existing_run,
            mapping=mapping,
            datatable=datatable,
            phase_checkpoint=phase_checkpoint,
            progress_callback=progress_callback,
            terminal_state=deferred_terminal_state,
            context=context,
            policy=policy,
            actor_id=actor_id,
        )
    if existing_run is not None and (existing_run.execution_options or {}).get(REPAIR):
        return repair_outputs(
            session,
            run=existing_run,
            mapping=mapping,
            datatable=datatable,
            phase_checkpoint=phase_checkpoint,
            progress_callback=progress_callback,
            terminal_state=deferred_terminal_state,
        )
    if existing_run is not None and (existing_run.execution_options or {}).get(CACHE_REPAIR_PARENT):
        return repair_materialization_cache(
            session,
            run=existing_run,
            mapping=mapping,
            datatable=datatable,
            phase_checkpoint=phase_checkpoint,
            progress_callback=progress_callback,
            terminal_state=deferred_terminal_state,
        )
    return materialize_tabular_ontology_mapping(
        session,
        mapping=mapping,
        datatable=datatable,
        tenant_id=tenant_id,
        actor_id=actor_id,
        allow_stale_schema=allow_stale_schema,
        include_inferred_relationships=include_inferred_relationships,
        materialization_context=context,
        projection_policy_id=policy.policy_id,
        projection_trigger_kind=trigger_kind,
        projection_stage_statuses=default_projection_stage_statuses(policy.stage_order),
        projection_metadata={
            "projection_policy_mode": policy.mode,
            "projection_stage_order": list(policy.stage_order),
            "projection_target_asset_key": policy.target_asset_key,
            "projection_checkpoint_asset_keys": list(policy.checkpoint_asset_keys),
            "ontology_contract": contract.to_dict(),
        },
        existing_run=existing_run,
        progress_callback=progress_callback,
        deferred_terminal_state=deferred_terminal_state,
        phase_checkpoint=phase_checkpoint,
        fenced_side_write=fenced_side_write,
        stage_timings_sec=stage_timings_sec,
        materialization_started_at=materialization_started,
    )


def _report_pre_core(
    callback: Callable[[str, int | None, int | None], None] | None,
    stage: str,
    completed: int,
) -> None:
    """Publish pre-core lifecycle boundaries without adding row-loop work."""

    if callback is not None:
        callback(stage, completed, 2)


def _fallback_mode_for_trigger(trigger_kind: str) -> str:
    if trigger_kind == PROJECTION_TRIGGER_MANUAL:
        return PROJECTION_POLICY_MANUAL
    if trigger_kind == PROJECTION_TRIGGER_PIPELINE:
        return PROJECTION_POLICY_EXPLICIT_CHECKPOINT
    return PROJECTION_POLICY_IMMEDIATE


__all__ = [
    "CONTEXT_POLICY_ID",
    "CONTEXT_POLICY_MODE",
    "CONTEXT_POLICY_STAGE_ORDER",
    "CONTEXT_ONTOLOGY_CONTRACT_MODE",
    "CONTEXT_ONTOLOGY_CONTRACT_STATUS",
    "CONTEXT_TRIGGER_KIND",
    "DEFAULT_PROJECTION_STAGE_ORDER",
    "PROJECTION_POLICY_DISABLED",
    "PROJECTION_POLICY_EXPLICIT_CHECKPOINT",
    "PROJECTION_POLICY_IMMEDIATE",
    "PROJECTION_POLICY_MANUAL",
    "PROJECTION_POLICY_MODES",
    "PROJECTION_POLICY_TERMINAL_ONLY",
    "PROJECTION_STAGE_DETERMINISTIC_RELATIONSHIPS",
    "PROJECTION_STAGE_ENTITY",
    "PROJECTION_STAGE_ENTITY_RESOLUTION",
    "PROJECTION_STAGE_GRAPH_WRITES",
    "PROJECTION_STAGE_INFERRED_RELATIONSHIPS",
    "PROJECTION_STAGE_PROFILE",
    "PROJECTION_STAGE_REVIEW",
    "PROJECTION_STAGE_STALE_CLEANUP",
    "PROJECTION_TRIGGER_EVENT",
    "PROJECTION_TRIGGER_MANUAL",
    "PROJECTION_TRIGGER_PIPELINE",
    "PROJECTION_TRIGGER_SCHEDULED",
    "ResolvedOntologyProjectionPolicy",
    "default_projection_stage_statuses",
    "normalize_projection_policy_mode",
    "normalize_projection_stage_order",
    "projection_request_for_document_entities_event",
    "projection_requests_for_datatable_event",
    "resolve_projection_policy",
    "resolve_projection_policy_for_event",
    "run_tabular_mapping_projection",
]
