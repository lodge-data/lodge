"""Governed mapping from DataTables into the ontology graph."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from contextlib import ExitStack
from time import process_time
from typing import Any

from sqlmodel import Session

from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.models.tables.tabular_ontology_schemas import INPUT_DIGEST_OPTION
from backend.modules.ontology.entity_profiles.service import materialize_entity_profiles_for_ids
from backend.modules.ontology.relationship_contributions.tabular_assertions import (
    tabular_relationship_ledger_mode,
)
from backend.modules.ontology.tabular_mapping.common import MappingValidationError
from backend.modules.ontology.tabular_mapping.materialization.batching import (
    DEFAULT_ROW_WRITE_BATCH_SIZE,
    MaterializedRowBatchWriter,
)
from backend.modules.ontology.tabular_mapping.materialization.batching_finalization import (
    finalize_time_series_outputs,
)
from backend.modules.ontology.tabular_mapping.materialization.compiled_rows import (
    can_compile_new_bundled_rows,
)
from backend.modules.ontology.tabular_mapping.materialization.entity_reuse import (
    certified_entity_baseline,
)
from backend.modules.ontology.tabular_mapping.materialization.existing_state import (
    load_existing_materialization_state,
)
from backend.modules.ontology.tabular_mapping.materialization.finalization import (
    finalize_materialization_run,
)
from backend.modules.ontology.tabular_mapping.materialization.initialization import (
    initialize_materialization_context,
    initialize_materialization_run,
)
from backend.modules.ontology.tabular_mapping.materialization.input_plan import (
    open_materialization_input,
)
from backend.modules.ontology.tabular_mapping.materialization.input_writes import (
    bind_materialization_input_writer,
    prepare_materialization_run_inputs,
)
from backend.modules.ontology.tabular_mapping.materialization.join_targets import (
    close_relationship_target_resolvers,
)
from backend.modules.ontology.tabular_mapping.materialization.keys import (
    _safe_row_key,
)
from backend.modules.ontology.tabular_mapping.materialization.post_row_finalize import (
    finalize_post_row_outputs,
)
from backend.modules.ontology.tabular_mapping.materialization.prepared_resume import (
    prepare_rows_with_durable_resume,
)
from backend.modules.ontology.tabular_mapping.materialization.progress import (
    FencedSideWrite,
    PhaseCheckpoint,
    ProgressCallback,
    StageTimings,
    activate_stage_sql_counter,
    instrument_progress_callback,
    record_stage_timing,
    report_progress,
    start_stage,
)
from backend.modules.ontology.tabular_mapping.materialization.projection import (
    start_tabular_materialization_projection,
)
from backend.modules.ontology.tabular_mapping.materialization.provenance import (
    _fail_run,
    _tabular_lineage_emitter,
    _tabular_property_provenance_emitter,
)
from backend.modules.ontology.tabular_mapping.materialization.refresh_run import (
    refresh_relationships as _refresh_relationships,
)
from backend.modules.ontology.tabular_mapping.materialization.relationship_refresh import (
    relationship_refresh_parent_id,
    relationship_refresh_refusal,
    require_relationship_refresh_parent,
)
from backend.modules.ontology.tabular_mapping.materialization.resume import prepare_resume
from backend.modules.ontology.tabular_mapping.materialization.row_source import RowSource
from backend.modules.ontology.tabular_mapping.materialization.rows import materialize_rows
from backend.modules.ontology.tabular_mapping.materialization.run_scratch import RunScratch
from backend.modules.ontology.tabular_mapping.materialization.schema_repair import (
    repin_for_materialization,
)
from backend.modules.ontology.tabular_mapping.materialization.source_snapshot import (
    materialization_source_snapshot,
)
from backend.modules.ontology.tabular_mapping.materialization.state import MaterializedRows
from backend.modules.ontology.tabular_mapping.validation import core as validation_core

from . import (
    relationship_inputs,
    relationship_preflight,
    scale_policy,
    terminal_state,
    time_series_shadow_store,
    unchanged_input,
)


def materialize_tabular_ontology_mapping(*args: Any, **kwargs: Any) -> Any:
    """Materialize one mapping with event dispatch aligned to durability.

    Request runs dispatch after the unit; dedicated workers dispatch after
    each durable phase and drop only the failed phase's uncommitted events.
    """
    from backend.modules.events.bus import deferred_dispatch

    with deferred_dispatch():
        return _materialize_tabular_ontology_mapping_unit(*args, **kwargs)


def _materialize_tabular_ontology_mapping_unit(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    tenant_id: uuid.UUID | None,
    actor_id: uuid.UUID | None,
    allow_stale_schema: bool = False,
    include_inferred_relationships: bool = True,
    materialization_context: dict[str, Any] | None = None,
    projection_policy_id: str | None = None,
    projection_trigger_kind: str | None = None,
    projection_stage_statuses: Mapping[str, Any] | None = None,
    projection_skipped_stages: Mapping[str, str] | None = None,
    projection_metadata: Mapping[str, Any] | None = None,
    existing_run: TabularOntologyMaterializationRun | None = None,
    progress_callback: ProgressCallback | None = None,
    deferred_terminal_state: terminal_state.MaterializationTerminalState | None = None,
    phase_checkpoint: PhaseCheckpoint | None = None,
    fenced_side_write: FencedSideWrite | None = None,
    stage_timings_sec: dict[str, float] | None = None,
    materialization_started_at: float | None = None,
) -> TabularOntologyMaterializationRun:
    timings_were_provided = stage_timings_sec is not None
    if stage_timings_sec is None:
        stage_timings_sec = StageTimings()
    activate_stage_sql_counter(reset=not timings_were_provided)
    materialization_started = materialization_started_at or start_stage()
    progress_callback = instrument_progress_callback(progress_callback, stage_timings_sec)

    def record(stage: str, started: float, items: int) -> None:
        record_stage_timing(stage_timings_sec, stage, started, items=items)

    stage_started = start_stage()
    run = initialize_materialization_run(
        session,
        mapping=mapping,
        datatable=datatable,
        tenant_id=tenant_id,
        actor_id=actor_id,
        existing_run=existing_run,
    )
    record("initialize_run", stage_started, 1)
    prepare_materialization_run_inputs(session, run)
    stage_started = start_stage()
    context, relationship_projection_enabled = initialize_materialization_context(
        materialization_context
    )
    record("initialize_context", stage_started, 1)
    refresh_parent: TabularOntologyMaterializationRun | None = None
    refresh_parent_id = relationship_refresh_parent_id(run)
    if refresh_parent_id is not None:
        try:
            refresh_parent = require_relationship_refresh_parent(
                latest=session.get(TabularOntologyMaterializationRun, refresh_parent_id),
                mapping=mapping,
                datatable=datatable,
            )
        except ValueError as exc:
            return _fail_run(
                session, run, str(exc), deferred_terminal_state=deferred_terminal_state
            )
    try:
        stage_started = start_stage()
        source_snapshot = materialization_source_snapshot(session, datatable=datatable, run=run)
        if not allow_stale_schema:
            repin_for_materialization(
                session,
                mapping=mapping,
                datatable=datatable,
                source_snapshot=source_snapshot,
                tenant_id=tenant_id,
            )
        validation = validation_core.validate_tabular_ontology_mapping(
            session,
            datatable=source_snapshot,
            tenant_id=tenant_id,
            mapping_config=mapping.mapping_config,
            allow_stale_schema=allow_stale_schema,
        )
        record("validate_mapping", stage_started, 1)
    except MappingValidationError as exc:
        return _fail_run(
            session,
            run,
            str(exc),
            deferred_terminal_state=deferred_terminal_state,
        )
    if refresh_parent is not None:
        refusal = (
            relationship_refresh_refusal(
                session,
                mapping=mapping,
                datatable=source_snapshot,
                validation=validation,
                # The run records what was requested; admission refuses a
                # refresh that asks for inference, whatever this call's default.
                include_inferred_relationships=bool(
                    (run.execution_options or {}).get("include_inferred_relationships")
                ),
            )
            if relationship_projection_enabled
            else "Relationships are disabled by the ontology contract."
        )
        if refusal is not None:
            return _fail_run(session, run, refusal, deferred_terminal_state=deferred_terminal_state)
    if refresh_parent is None:
        # A relationship refresh copies its parent's outputs, so it never
        # keeps a load and its digest would never be compared.
        stage_started = start_stage()
        digest = unchanged_input.input_digest(
            session, run=run, mapping=mapping, datatable=source_snapshot, validation=validation
        )
        kept = None
        if digest is not None:
            run.execution_options = {**(run.execution_options or {}), INPUT_DIGEST_OPTION: digest}
            kept = unchanged_input.unchanged_load(
                session, run=run, mapping=mapping, datatable=datatable, digest=digest
            )
        record("compare_unchanged_input", stage_started, 1)
        if kept is not None:
            prior, dependencies = kept
            return unchanged_input.keep_unchanged_load(
                session,
                run=run,
                prior=prior,
                dependencies=dependencies,
                deferred_terminal_state=deferred_terminal_state,
            )
        if digest is not None and phase_checkpoint is not None:
            # Recording the digest locks the lifecycle row, and reading changed rows
            # reports progress on that row from another connection at every step.
            phase_checkpoint()
    stage_started = start_stage()
    with (
        open_materialization_input(
            session,
            run=run,
            mapping=mapping,
            datatable=datatable,
            validation=validation,
            check=lambda: report_progress(progress_callback, "reading_rows", 0, None),
            include_inferred_relationships=(
                relationship_projection_enabled and include_inferred_relationships
            ),
            source_metrics=getattr(stage_timings_sec, "source_metrics", None),
            execution_datatable=source_snapshot,
            progress_callback=progress_callback,
        ) as input_plan,
        ExitStack() as run_scratch,
    ):
        _row_stream = input_plan.stream
        entity_baseline = (
            certified_entity_baseline(session, run=run, mapping=mapping, datatable=datatable)
            if input_plan.selected is None and refresh_parent is None
            else None
        )
        datatable = source_snapshot
        if entity_baseline is not None:
            assert entity_baseline.completed_at is not None
            run.execution_options = {
                **(run.execution_options or {}),
                "input_delta": {
                    **((run.execution_options or {}).get("input_delta") or {}),
                    "entity_baseline_run_id": str(entity_baseline.id),
                    "entity_baseline_completed_at": entity_baseline.completed_at.isoformat(),
                },
            }
        record("open_row_stream", stage_started, 1)
        stage_started = start_stage()
        row_count = _row_stream.row_count or 0
        record("read_rows", stage_started, row_count)
        stage_started = start_stage()
        validation = scale_policy.optimize_large_materialization(
            validation,
            row_count=row_count,
            mapping_config=mapping.mapping_config or {},
        )
        set_based_property_provenance = (
            session.get_bind().dialect.name == "postgresql"
            and validation.property_provenance_mode == "property"
        )
        run.execution_options = {
            **(run.execution_options or {}),
            "large_run_policy": scale_policy.large_materialization_policy(
                validation,
                row_count=row_count,
                mapping_config=mapping.mapping_config or {},
            ),
        }
        record("optimize_large_mapping", stage_started, row_count)
        if phase_checkpoint is not None:
            # Input selection and policy dirty the lifecycle row. Release its
            # fenced write before reporting from a separate transaction.
            phase_checkpoint()
        report_progress(
            progress_callback,
            "reading_rows",
            0,
            int(datatable.row_count or 0),
        )
        report_progress(progress_callback, "preparing_rows", 0, row_count)
        stage_started = start_stage()
        cpu_started = process_time()
        row_loop_started = {"value": False}
        scan_stage = {"value": "preparing_rows"}
        source_rows = RowSource.from_stream(
            _row_stream,
            stage=lambda: scan_stage["value"],
            progress_callback=progress_callback,
            suspend_progress=lambda: row_loop_started["value"],
            stage_timings=stage_timings_sec,
        )
        run_scratch.callback(source_rows.close)
        scratch = (
            RunScratch(
                session,
                run_id=run.id,
                project_id=mapping.project_id,
                tenant_id=tenant_id,
            )
            if session.get_bind().dialect.name == "postgresql"
            else None
        )
        rows = prepare_rows_with_durable_resume(
            session,
            run=run,
            mapping=mapping,
            datatable=datatable,
            validation=validation,
            source_rows=source_rows,
            scratch=scratch,
            phase_checkpoint=phase_checkpoint,
            deferred_terminal_state=deferred_terminal_state,
            progress_callback=progress_callback,
        )
        record_stage_timing(
            stage_timings_sec,
            "prepare_rows",
            stage_started,
            cpu_started_at=cpu_started,
            items=row_count,
        )
        if isinstance(rows, TabularOntologyMaterializationRun):
            return rows
        report_progress(progress_callback, "preparing_rows", row_count, row_count)
        run_scratch.callback(rows.close)
        relationship_rows = source_rows if validation.relationships_from_every_source_row else rows
        # Validate target readiness before opening a projection. A rejected
        # mapping must not leave a running projection audit record behind.
        scan_stage["value"] = "checking_relationship_targets"
        relationship_failure = relationship_preflight.relationship_preflight_failure(
            session,
            run=run,
            project_id=mapping.project_id,
            tenant_id=tenant_id,
            mapping_id=mapping.id,
            validation=validation,
            rows=relationship_rows,
            relationships_enabled=relationship_projection_enabled,
            stage_timings_sec=stage_timings_sec,
            deferred_terminal_state=deferred_terminal_state,
        )
        if relationship_failure is not None:
            return relationship_failure
        stage_started = start_stage()
        lineage_emitter = _tabular_lineage_emitter(
            materialization_context=context,
            actor_id=actor_id,
        )
        property_provenance_emitter = _tabular_property_provenance_emitter(context)
        record(
            "initialize_provenance_emitters",
            stage_started,
            len(validation.property_mappings) + len(validation.relationship_mappings),
        )
        stage_started = start_stage()
        projection_run, projection_envelope, relationship_projection_envelope = (
            start_tabular_materialization_projection(
                session,
                mapping=mapping,
                datatable=datatable,
                run=run,
                validation_entity_type=validation.entity_type,
                tenant_id=tenant_id,
                actor_id=actor_id,
                context=context,
                projection_policy_id=projection_policy_id,
                projection_trigger_kind=projection_trigger_kind,
                projection_stage_statuses=projection_stage_statuses,
                projection_metadata=projection_metadata,
            )
        )
        record("start_projection_run", stage_started, 1)
        run_scratch.enter_context(
            bind_materialization_input_writer(session, run, projection_envelope)
        )

        # Recover before target setup; retries use bounded direct-target windows.
        # The relationship pass still receives every source observation.
        scan_stage["value"] = "verifying_resume"
        stage_started = start_stage()
        # A refresh writes nothing a resume could reuse: rerunning it finds the
        # outputs an interrupted attempt wrote already present.
        resume_state, cursor_recorder = (
            (None, None)
            if refresh_parent is not None
            else prepare_resume(
                session,
                run=run,
                mapping=mapping,
                datatable=datatable,
                tenant_id=tenant_id,
                validation=validation,
                rows=rows,
                projection_envelope=projection_envelope,
                relationship_projection_envelope=relationship_projection_envelope,
                phase_checkpoint=phase_checkpoint,
                scratch=scratch,
                source_snapshot_token=_row_stream.snapshot_token,
            )
        )
        record("prepare_resume", stage_started, rows.count)
        affected_scope = input_plan.seed_scope(scratch)
        if affected_scope is not None:
            affected_scope.capture_prior_entities(
                session,
                mapping_id=mapping.id,
                project_id=mapping.project_id,
                tenant_id=tenant_id,
                project_branch_id=run.project_branch_id,
            )
        if affected_scope is not None and phase_checkpoint is not None:
            phase_checkpoint()
        reuse_direct_relationship_windows = (
            resume_state is not None and validation.relationships_from_every_source_row
        )

        scan_stage["value"] = "loading_relationship_targets"
        relationship_contribution_ids, resolved_relationship_mappings = (
            relationship_inputs.load_relationship_inputs(
                session,
                tenant_id=tenant_id,
                project_id=mapping.project_id,
                projection_envelope=relationship_projection_envelope,
                validation=validation,
                rows=relationship_rows,
                relationships_enabled=relationship_projection_enabled,
                stage_timings_sec=stage_timings_sec,
                reuse_direct_target_windows=reuse_direct_relationship_windows,
                run=run,
                source_mapping=mapping,
                source_datatable=datatable,
                scratch=scratch,
                phase_checkpoint=phase_checkpoint,
                progress_callback=progress_callback,
            )
        )
        # Join-form targets are paged from a DuckDB scratch database that
        # lives exactly as long as the row stream it was built from.
        run_scratch.callback(close_relationship_target_resolvers, resolved_relationship_mappings)
        stage_started = start_stage()
        compiled_rows_enabled = can_compile_new_bundled_rows(
            relationship_ledger_mode=tabular_relationship_ledger_mode(),
            validation=validation,
            mapping_id=mapping.id,
            projection_envelope=projection_envelope,
            relationship_projection_envelope=relationship_projection_envelope,
            relationship_projection_enabled=relationship_projection_enabled,
            resolved_relationship_mappings=resolved_relationship_mappings,
            ts_shadow_by_row_key=None,
        )
        record("select_row_compiler", stage_started, 1)
        scan_stage["value"] = "loading_existing_outputs"
        stage_started = start_stage()
        existing_state = load_existing_materialization_state(
            session,
            mapping=mapping,
            datatable=datatable,
            tenant_id=tenant_id,
            validation=validation,
            rows=relationship_rows,
            relationship_projection_enabled=relationship_projection_enabled,
            resolved_relationship_mappings=resolved_relationship_mappings,
            stage_timings_sec=stage_timings_sec,
            skip_legacy_output_hydration=compiled_rows_enabled,
            skip_relationship_cache_preload=reuse_direct_relationship_windows,
            restart_scratch=scratch,
            progress_callback=progress_callback,
        )
        record("load_existing_state", stage_started, row_count)
        datatable_had_prior_tabular_contributions = (
            existing_state.datatable_had_prior_tabular_contributions
        )
        existing = existing_state.existing
        existing_entities_by_id = existing_state.existing_entities_by_id
        relationship_cache = existing_state.relationship_cache
        if refresh_parent is not None:
            return _refresh_relationships(
                session,
                parent=refresh_parent,
                mapping=mapping,
                datatable=datatable,
                run=run,
                validation=validation,
                tenant_id=tenant_id,
                actor_id=actor_id,
                relationship_rows=relationship_rows,
                existing_state=existing_state,
                relationship_contribution_ids=relationship_contribution_ids,
                resolved_relationship_mappings=resolved_relationship_mappings,
                lineage_emitter=lineage_emitter,
                property_provenance_emitter=property_provenance_emitter,
                projection_run=projection_run,
                projection_envelope=projection_envelope,
                relationship_projection_envelope=relationship_projection_envelope,
                context=context,
                scratch=scratch,
                progress_callback=progress_callback,
                phase_checkpoint=phase_checkpoint,
                fenced_side_write=fenced_side_write,
                stage_timings_sec=stage_timings_sec,
                deferred_terminal_state=deferred_terminal_state,
            )
        scan_stage["value"] = "folding_time_series_values"
        ts_shadow_by_row_key = time_series_shadow_store.time_series_shadow_lookup_for_rows(
            time_series_properties=validation.time_series_properties,
            prepared_rows=rows,
            source_rows=source_rows,
            identity_columns=validation.identity_columns,
            row_key_for=lambda row: _safe_row_key(
                datatable_id=datatable.id, validation=validation, row=row
            ),
            native_store=rows.native_store,
            progress_callback=progress_callback,
        )
        if ts_shadow_by_row_key is not None:
            run_scratch.callback(ts_shadow_by_row_key.close)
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
            rows_total=rows.count,
            progress_callback=progress_callback,
            phase_checkpoint=phase_checkpoint,
            fenced_side_write=fenced_side_write,
            cursor_recorder=cursor_recorder,
            lineage_emitter=lineage_emitter,
            defer_entity_lineage=(
                validation.aggregation == "row_per_entity"
                and rows.count >= scale_policy.LARGE_MATERIALIZATION_ROWS
                and session.get_bind().dialect.name == "postgresql"
            ),
            set_based_property_provenance=set_based_property_provenance,
            scratch=scratch,
            affected_scope=affected_scope,
        )
        stage_started = start_stage()
        batch_writer.prepare()
        record("prepare_batch_writer", stage_started, rows.count)
        row_loop_started["value"] = True
        report_progress(progress_callback, "projecting_entities", 0, rows.count)
        stage_started = start_stage()
        cpu_started = process_time()
        row_result = materialize_rows(
            session,
            rows=rows,
            mapping=mapping,
            datatable=datatable,
            run=run,
            validation=validation,
            tenant_id=tenant_id,
            actor_id=actor_id,
            relationship_projection_enabled=relationship_projection_enabled,
            lineage_emitter=lineage_emitter,
            projection_envelope=projection_envelope,
            relationship_projection_envelope=relationship_projection_envelope,
            existing=existing,
            existing_entities_by_id=existing_entities_by_id,
            relationship_cache=relationship_cache,
            relationship_contribution_ids=relationship_contribution_ids,
            resolved_relationship_mappings=resolved_relationship_mappings,
            progress_callback=progress_callback,
            ts_shadow_by_row_key=ts_shadow_by_row_key,
            trust_prepared_time_series_shadows=rows.trusted_prepared_time_series_shadows,
            write_batch_size=DEFAULT_ROW_WRITE_BATCH_SIZE,
            drain_batch=batch_writer.drain,
            relationship_drain_batch=batch_writer.drain_relationship_batch,
            set_based_property_provenance=set_based_property_provenance,
            defer_entity_lineage=batch_writer.defer_entity_lineage,
            relationship_rows=relationship_rows,
            result=(
                resume_state.result
                if resume_state is not None
                else MaterializedRows(scratch=scratch)
            ),
            skip_rows=resume_state.skip_rows if resume_state is not None else 0,
            entity_reuse_before=(
                entity_baseline.completed_at if entity_baseline is not None else None
            ),
            stage_timings_sec=stage_timings_sec,
        )
        record_stage_timing(
            stage_timings_sec,
            "materialize_rows",
            stage_started,
            cpu_started_at=cpu_started,
            items=row_result.row_count,
        )
        input_plan.publish_indexes()
        finalize_post_row_outputs(
            session,
            batch_writer=batch_writer,
            row_result=row_result,
            projection_envelope=projection_envelope,
            run=run,
            entity_type=validation.entity_type,
            lineage_emitter=lineage_emitter,
            progress_callback=progress_callback,
            phase_checkpoint=phase_checkpoint,
            stage_timings_sec=stage_timings_sec,
            source_observations=rows.source_observation_count,
        )
        return finalize_materialization_run(
            session,
            mapping=mapping,
            datatable=datatable,
            run=run,
            validation=validation,
            tenant_id=tenant_id,
            actor_id=actor_id,
            profile_materializer=materialize_entity_profiles_for_ids,
            rows=rows,
            row_result=row_result,
            existing=existing,
            datatable_had_prior_tabular_contributions=(datatable_had_prior_tabular_contributions),
            projection_run=projection_run,
            projection_envelope=projection_envelope,
            relationship_projection_envelope=relationship_projection_envelope,
            relationship_projection_enabled=relationship_projection_enabled,
            include_inferred_relationships=include_inferred_relationships,
            context=context,
            lineage_emitter=lineage_emitter,
            projection_skipped_stages=projection_skipped_stages,
            progress_callback=progress_callback,
            phase_checkpoint=phase_checkpoint,
            stage_timings_sec=stage_timings_sec,
            materialization_started=materialization_started,
            deferred_terminal_state=deferred_terminal_state,
            persist_stage_timings=batch_writer.persist_stage_timings,
            affected_scope=affected_scope,
            finalize_published_outputs=lambda: finalize_time_series_outputs(
                batch_writer, failure_count=row_result.failure_count
            ),
        )
