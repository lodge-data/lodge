"""Stale-output cleanup for tabular ontology materialization."""

from __future__ import annotations

import uuid
from collections.abc import Callable

from sqlalchemy import update
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import (
    current_project_branch_id,
)
from backend.core.ontology.branch_visibility import main_owned_clause
from backend.models.base import utcnow
from backend.models.knowledge.entities import ARCHIVE_REASON_SOURCE_REMOVED, Entity
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.foreign_inbound import (
    SOURCE_ROW_REMOVED_REASON,
    tombstone_archived_with_inbound_links,
)
from backend.modules.ontology.geo.writer import (
    delete_geo_positions_for_entity_ids,
)
from backend.modules.ontology.operations.object_state import (
    ensure_branch_entities,
)
from backend.modules.ontology.projection.contract import ProjectionEnvelope
from backend.modules.ontology.resolution.helpers import (
    supersede_open_decisions_for_inactivated_entities,
)
from backend.modules.ontology.tabular_mapping.common import (
    MappingValidation,
    _tenant_filter,
    normalized_row_filter,
)
from backend.modules.ontology.tabular_mapping.materialization.affected_scope import AffectedRowScope
from backend.modules.ontology.tabular_mapping.materialization.cleanup_relationship_outputs import (
    delete_stale_relationship_outputs,
)
from backend.modules.ontology.tabular_mapping.materialization.cleanup_types import (
    StaleCleanupSummary,
)
from backend.modules.ontology.tabular_mapping.materialization.departed_properties import (
    strip_departed_mapping_properties,
)
from backend.modules.ontology.tabular_mapping.materialization.existing_contributions import (
    ExistingContributionCache,
)
from backend.modules.ontology.tabular_mapping.materialization.input_writes import (
    materialization_input_write,
)
from backend.modules.ontology.tabular_mapping.materialization.merged_member_sources import (
    MergedMemberSources,
)
from backend.modules.ontology.tabular_mapping.materialization.predecessor_orphans import (
    archive_stale_orphan_entities as _archive_stale_orphan_entities,
)
from backend.modules.ontology.tabular_mapping.materialization.progress import (
    ProgressCallback,
    StageTimings,
    record_stage_timing,
    report_progress,
    start_stage,
)
from backend.modules.ontology.tabular_mapping.materialization.property_purge import (
    purge_stale_entity_properties,
)
from backend.modules.ontology.tabular_mapping.materialization.stale_output_rows import (
    archive_untracked_mapping_entities,
    delete_stale_contribution_rows,
    missing_legacy_entity_key_windows,
)
from backend.modules.ontology.tabular_mapping.materialization.stale_output_rows import (
    entity_ids_with_other_contributions as _entity_ids_with_other_contributions,
)
from backend.modules.ontology.tabular_mapping.materialization.state import MaterializedRows
from backend.modules.ontology.tabular_mapping.materialization.type_cleanup import (
    archive_stale_type_mismatched_entities,
)
from backend.modules.ontology.tabular_mapping.replacement import replaced_chain
from backend.modules.ontology.tabular_mapping.validation.fields import (
    MISSING_SOURCE_ROW_POLICY_KEEP,
    normalize_missing_source_row_policy,
)
from backend.modules.project_branches.copy_on_write_bulk import visible_rows_for_kind


def cleanup_stale_materialized_outputs(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    validation: MappingValidation,
    tenant_id: uuid.UUID | None,
    datatable_had_prior_tabular_contributions: bool,
    existing: ExistingContributionCache,
    row_result: MaterializedRows,
    relationship_ledger_mode: str,
    relationship_projection_envelope: ProjectionEnvelope,
    run: TabularOntologyMaterializationRun,
    progress_callback: ProgressCallback | None = None,
    phase_checkpoint: Callable[[], None] | None = None,
    stage_timings_sink: dict[str, float] | None = None,
    affected_scope: AffectedRowScope | None = None,
) -> StaleCleanupSummary:
    if affected_scope is not None and (
        row_result.scratch is None
        or affected_scope.run_id != run.id
        or affected_scope.generation != row_result.scratch.generation
    ):
        raise ValueError("affected cleanup requires the current durable run generation")
    keep_missing_rows = (
        normalize_missing_source_row_policy(mapping.mapping_config)
        == MISSING_SOURCE_ROW_POLICY_KEEP
    )
    merged_sources = MergedMemberSources(
        session, mapping=mapping, row_result=row_result, affected_scope=affected_scope
    )
    merged_sources.restore_removed()
    untracked_entity_count = (
        0
        if affected_scope is not None or keep_missing_rows
        else archive_untracked_mapping_entities(
            session,
            mapping=mapping,
            datatable=datatable,
            tenant_id=tenant_id,
            merged_sources=merged_sources,
            progress_callback=progress_callback,
            phase_checkpoint=phase_checkpoint,
        )
    )
    if not datatable_had_prior_tabular_contributions:
        return StaleCleanupSummary(
            stale_entity_key_count=0,
            stale_orphan_entity_count=untracked_entity_count,
            stale_type_mismatched_entity_count=0,
            stale_relationship_contribution_count=0,
            stale_relationship_edge_count=0,
            predecessor_mapping_ids=[],
            predecessor_relationship_mapping_ids=[],
            stage_timings_sec={},
        )
    stage_timings_sec: dict[str, float] = StageTimings()
    _cleanup_steps_total = 7
    _cleanup_step = 0

    def _report_cleanup_step() -> None:
        nonlocal _cleanup_step
        _cleanup_step += 1
        report_progress(
            progress_callback, "cleaning_stale_outputs", _cleanup_step, _cleanup_steps_total
        )

    def _probe_cleanup() -> None:
        report_progress(
            progress_callback, "cleaning_stale_outputs", _cleanup_step, _cleanup_steps_total
        )

    report_progress(progress_callback, "cleaning_stale_outputs", 0, _cleanup_steps_total)
    stage_started = start_stage()
    scratch = row_result.scratch
    stale_entity_key_windows = (
        []
        if keep_missing_rows
        else (
            missing_legacy_entity_key_windows(existing, row_result.seen_entity_keys)
            if scratch is None
            else scratch.missing_entity_key_windows(
                existing.iter_prior_keys()
                if affected_scope is None
                else affected_scope.prior_keys(
                    session,
                    mapping_id=mapping.id,
                    tenant_id=tenant_id,
                    project_branch_id=current_project_branch_id(),
                )
            )
        )
    )
    stale_entity_key_count = 0
    # Records another source keeps alive stay, but lose this mapping's facts
    # once its stale contributions are gone (purged below).
    retained_stale_entity_ids: set[uuid.UUID] = set()
    for stale_entity_keys in stale_entity_key_windows:
        existing.prefetch(stale_entity_keys, recover_archived=False)
        stale_entity_key_count += len(stale_entity_keys)
        archived_entity_ids: list[uuid.UUID] = []
        stale_entity_ids = [
            entity_id
            for key in stale_entity_keys
            if (entity_id := existing[key].entity_id) is not None
        ]
        # A merged record goes by its whole group's sources: one a member still
        # supports stays, and one whose last member just left goes with it.
        kept_by_members = merged_sources.kept(stale_entity_ids)
        stale_entity_ids += merged_sources.left_without_sources(stale_entity_ids)
        if current_project_branch_id() is None:
            protected = _entity_ids_with_other_contributions(
                session,
                entity_ids=stale_entity_ids,
                datatable_id=datatable.id,
                tenant_id=tenant_id,
                mapping_id=mapping.id,
                affected_scope=affected_scope,
            )
            protected |= kept_by_members
            retained_stale_entity_ids.update(protected)
            for offset in range(0, len(stale_entity_ids), 5_000):
                chunk = [
                    entity_id
                    for entity_id in stale_entity_ids[offset : offset + 5_000]
                    if entity_id not in protected
                ]
                if not chunk:
                    continue
                archive_statement = update(Entity).where(
                    col(Entity.id).in_(chunk),
                    col(Entity.project_id) == mapping.project_id,
                    main_owned_clause(Entity),
                    col(Entity.archived_at).is_(None),
                )
                archive_statement = _tenant_filter(
                    archive_statement,
                    Entity,
                    tenant_id,
                )
                with materialization_input_write(session, "entity", chunk):
                    archived_chunk = list(
                        session.scalars(
                            archive_statement.values(
                                archived_at=utcnow(), archived_reason=ARCHIVE_REASON_SOURCE_REMOVED
                            ).returning(Entity.id)
                        )
                    )
                tombstone_archived_with_inbound_links(
                    session,
                    mapping.project_id,
                    archived_chunk,
                    reason=SOURCE_ROW_REMOVED_REASON,
                )
                archived_entity_ids.extend(archived_chunk)
        else:
            visible_by_logical_id = visible_rows_for_kind(
                session,
                Entity,
                stale_entity_ids,
                resource_kind="entity",
            )
            visible_entities = [
                entity
                for entity in visible_by_logical_id.values()
                if entity.project_id == mapping.project_id
                and entity.tenant_id == tenant_id
                and entity.archived_at is None
            ]
            protected = _entity_ids_with_other_contributions(
                session,
                entity_ids=[entity.id for entity in visible_entities],
                datatable_id=datatable.id,
                tenant_id=tenant_id,
                mapping_id=mapping.id,
                affected_scope=affected_scope,
            )
            protected |= {
                entity.id
                for logical_id, entity in visible_by_logical_id.items()
                if logical_id in kept_by_members
            }
            retained_stale_entity_ids.update(protected)
            for offset in range(0, len(visible_entities), 5_000):
                writable = ensure_branch_entities(
                    session,
                    [
                        entity
                        for entity in visible_entities[offset : offset + 5_000]
                        if entity.id not in protected
                    ],
                )
                for entity in writable:
                    entity.archived_at = utcnow()
                    entity.archived_reason = ARCHIVE_REASON_SOURCE_REMOVED
                    session.add(entity)
                    archived_entity_ids.append(entity.id)
        supersede_open_decisions_for_inactivated_entities(
            session,
            entity_ids=archived_entity_ids,
            note="superseded because the entity was removed by materialization cleanup",
        )
        delete_geo_positions_for_entity_ids(session, archived_entity_ids)
        existing.release_window()
        _probe_cleanup()
    record_stage_timing(
        stage_timings_sec,
        "archive_removed_entities",
        stage_started,
        items=stale_entity_key_count,
    )
    _report_cleanup_step()

    stage_started = start_stage()
    session.flush()
    record_stage_timing(stage_timings_sec, "flush_pending_changes", stage_started, items=1)
    stage_started = start_stage()
    predecessor_ids_stmt = _tenant_filter(
        select(TabularOntologyMapping).where(
            col(TabularOntologyMapping.datatable_id) == datatable.id,
            col(TabularOntologyMapping.id) != mapping.id,
            col(TabularOntologyMapping.status).in_(["superseded", "retired", "purged"]),
            col(TabularOntologyMapping.project_branch_id).is_not_distinct_from(
                current_project_branch_id()
            ),
            TabularOntologyMapping.mapping_config["entity_type"].astext == validation.entity_type,
        ),
        TabularOntologyMapping,
        tenant_id,
    )
    # Approval versions one entity type and row filter at a time. Cleanup must
    # use that same boundary, preserving sibling mappings over other rows.
    predecessor_relationship_mapping_ids = []
    replaced = replaced_chain(session, mapping)
    if affected_scope is None:
        current_filter = normalized_row_filter(mapping.mapping_config)
        predecessor_relationship_mapping_ids = [
            predecessor.id
            for predecessor in session.scalars(predecessor_ids_stmt)
            if normalized_row_filter(predecessor.mapping_config) == current_filter
        ]
        # A declared replacement on another table is a predecessor too.
        predecessor_relationship_mapping_ids += [
            mapping_id
            for mapping_id in replaced.mapping_ids
            if mapping_id not in predecessor_relationship_mapping_ids
        ]
    predecessor_mapping_ids = (
        predecessor_relationship_mapping_ids if row_result.entity_count > 0 else []
    )
    record_stage_timing(
        stage_timings_sec,
        "load_predecessor_mappings",
        stage_started,
        items=len(predecessor_mapping_ids),
    )
    _report_cleanup_step()
    stale_orphan_entity_count = untracked_entity_count
    stage_started = start_stage()
    if predecessor_mapping_ids and not keep_missing_rows:
        stale_orphan_entity_count += _archive_stale_orphan_entities(
            session,
            mapping=mapping,
            datatable=datatable,
            validation=validation,
            tenant_id=tenant_id,
            run=run,
            predecessor_mapping_ids=predecessor_mapping_ids,
            replaced_datatable_ids=replaced.datatable_ids,
            merged_sources=merged_sources,
            progress_callback=progress_callback,
            phase_checkpoint=phase_checkpoint,
        )
    record_stage_timing(
        stage_timings_sec,
        "archive_predecessor_orphans",
        stage_started,
        items=stale_orphan_entity_count,
    )
    _report_cleanup_step()
    stage_started = start_stage()
    stale_type_mismatched_entity_count = (
        0
        if affected_scope is not None
        else archive_stale_type_mismatched_entities(
            session,
            mapping=mapping,
            datatable=datatable,
            tenant_id=tenant_id,
            merged_sources=merged_sources,
            progress_callback=progress_callback,
            phase_checkpoint=phase_checkpoint,
        )
    )
    record_stage_timing(
        stage_timings_sec,
        "archive_type_mismatches",
        stage_started,
        items=stale_type_mismatched_entity_count,
    )
    _report_cleanup_step()
    stage_started = start_stage()
    if keep_missing_rows:
        stale_relationship_contribution_count, stale_relationship_edge_count = 0, 0
    else:
        stale_relationship_contribution_count, stale_relationship_edge_count = (
            delete_stale_relationship_outputs(
                session,
                mapping=mapping,
                datatable=datatable,
                tenant_id=tenant_id,
                relationship_projection_envelope=relationship_projection_envelope,
                row_result=row_result,
                relationship_ledger_mode=relationship_ledger_mode,
                affected_scope=affected_scope,
                predecessor_relationship_mapping_ids=predecessor_relationship_mapping_ids,
                stage_timings_sec=stage_timings_sec,
                stage_timings_sink=stage_timings_sink,
                progress_callback=progress_callback,
                phase_checkpoint=phase_checkpoint,
            )
        )
    record_stage_timing(
        stage_timings_sec,
        "delete_relationship_outputs",
        stage_started,
        items=stale_relationship_contribution_count + stale_relationship_edge_count,
    )
    _report_cleanup_step()
    stage_started = start_stage()
    stale_contribution_row_count = (
        0
        if keep_missing_rows
        else delete_stale_contribution_rows(
            session,
            mapping=mapping,
            tenant_id=tenant_id,
            run=run,
            predecessor_mapping_ids=predecessor_mapping_ids,
            predecessor_relationship_mapping_ids=predecessor_relationship_mapping_ids,
            current_projection_run_id=relationship_projection_envelope.run_id,
            affected_scope=affected_scope,
            active_run_generation=(
                row_result.scratch.generation if row_result.scratch is not None else None
            ),
            phase_checkpoint=phase_checkpoint,
            progress_callback=progress_callback,
        )
    )
    record_stage_timing(
        stage_timings_sec,
        "delete_contribution_rows",
        stage_started,
        items=stale_contribution_row_count,
    )
    _report_cleanup_step()
    stage_started = start_stage()
    # Each window reports its own chunk progress; publish the run-wide count
    # so the stage reads "n of all entities", not "5,000 of 5,000".
    purged_offset = 0

    def window_progress(stage: str, completed: int | None, _total: int | None) -> None:
        report_progress(
            progress_callback, stage, purged_offset + (completed or 0), row_result.entity_count
        )

    for entity_id_window in row_result.entity_id_windows(5_000, distinct=True):
        purged_window = purge_stale_entity_properties(
            session,
            mapping=mapping,
            validation=validation,
            tenant_id=tenant_id,
            materialized_entity_ids=set(entity_id_window),
            projection_run_id=relationship_projection_envelope.run_id,
            progress_callback=window_progress,
        )
        purged_offset += len(entity_id_window)
        row_result.mark_property_purged(purged_window)
    strip_departed_mapping_properties(
        session,
        mapping=mapping,
        entity_type=validation.entity_type,
        tenant_id=tenant_id,
        entity_ids=retained_stale_entity_ids,
        projection_run_id=relationship_projection_envelope.run_id,
    )
    record_stage_timing(
        stage_timings_sec,
        "purge_entity_properties",
        stage_started,
        items=row_result.entity_count,
    )
    _report_cleanup_step()
    return StaleCleanupSummary(
        stale_entity_key_count=stale_entity_key_count,
        stale_orphan_entity_count=stale_orphan_entity_count,
        stale_type_mismatched_entity_count=stale_type_mismatched_entity_count,
        stale_relationship_contribution_count=stale_relationship_contribution_count,
        stale_relationship_edge_count=stale_relationship_edge_count,
        predecessor_mapping_ids=predecessor_mapping_ids,
        predecessor_relationship_mapping_ids=predecessor_relationship_mapping_ids,
        stage_timings_sec=stage_timings_sec,
    )
