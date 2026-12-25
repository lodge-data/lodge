"""Stale-output cleanup for tabular ontology materialization."""

from __future__ import annotations

import uuid
from collections.abc import Callable

from sqlmodel import Session

from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
)
from backend.modules.ontology.projection.contract import ProjectionEnvelope
from backend.modules.ontology.relationship_contributions.service import (
    delete_stale_relationship_contributions,
    delete_stale_relationship_contributions_using_active_key_table,
)
from backend.modules.ontology.tabular_mapping.materialization.affected_scope import AffectedRowScope
from backend.modules.ontology.tabular_mapping.materialization.cleanup_progress import (
    CleanupPageProgress,
)
from backend.modules.ontology.tabular_mapping.materialization.predecessor_cleanup import (
    delete_predecessor_relationship_outputs,
)
from backend.modules.ontology.tabular_mapping.materialization.progress import (
    ProgressCallback,
    record_stage_timing,
    start_stage,
)
from backend.modules.ontology.tabular_mapping.materialization.relationship_bundles import (
    delete_stale_relationship_bundles,
)
from backend.modules.ontology.tabular_mapping.materialization.stale_output_rows import (
    delete_legacy_stale_relationship_edges,
)
from backend.modules.ontology.tabular_mapping.materialization.state import MaterializedRows


def delete_stale_relationship_outputs(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    tenant_id: uuid.UUID | None,
    relationship_projection_envelope: ProjectionEnvelope,
    row_result: MaterializedRows,
    relationship_ledger_mode: str,
    predecessor_relationship_mapping_ids: list[uuid.UUID],
    stage_timings_sec: dict[str, float],
    progress_callback: ProgressCallback | None = None,
    phase_checkpoint: Callable[[], None] | None = None,
    stage_timings_sink: dict[str, float] | None = None,
    affected_scope: AffectedRowScope | None = None,
) -> tuple[int, int]:
    scratch = row_result.scratch
    stale_relationship_contribution_count = 0
    stage_started = start_stage()
    stale_relationship_edge_count = delete_stale_relationship_bundles(
        session,
        tenant_id=tenant_id,
        project_id=mapping.project_id,
        project_branch_id=relationship_projection_envelope.project_branch_id,
        mapping_id=mapping.id,
        affected_scope=affected_scope,
        active_row_keys=(
            row_result.seen_entity_keys
            if scratch is None and relationship_ledger_mode == "bundled"
            else set()
        ),
        active_run_id=(
            scratch.run_id
            if scratch is not None and relationship_ledger_mode == "bundled"
            else None
        ),
        active_run_generation=(
            scratch.generation
            if scratch is not None and relationship_ledger_mode == "bundled"
            else None
        ),
        phase_checkpoint=phase_checkpoint,
    )
    record_stage_timing(
        stage_timings_sec,
        "delete_relationship_outputs.current_bundles",
        stage_started,
        items=stale_relationship_edge_count,
    )
    stage_started = start_stage()
    if scratch is None:
        deleted_count, deleted_edge_count = delete_stale_relationship_contributions(
            session,
            tenant_id=tenant_id,
            project_id=mapping.project_id,
            projector_id=relationship_projection_envelope.projector_id,
            write_scope=relationship_projection_envelope.write_scope,
            active_contribution_keys=row_result.seen_relationship_keys,
            active_tabular_assertion_ids=row_result.seen_tabular_relationship_assertion_ids,
        )
    else:
        deleted_count, deleted_edge_count = (
            delete_stale_relationship_contributions_using_active_key_table(
                session,
                tenant_id=tenant_id,
                project_id=mapping.project_id,
                projector_id=relationship_projection_envelope.projector_id,
                write_scope=relationship_projection_envelope.write_scope,
                active_key_run_id=scratch.run_id,
                active_key_generation=scratch.generation,
                active_assertion_run_id=scratch.run_id,
                checkpoint=phase_checkpoint,
                page_observer=CleanupPageProgress(
                    stage_timings_sec, progress_callback, stage_timings_sink
                ),
                stage_timings=stage_timings_sec,
                affected_scope=affected_scope,
            )
        )
    record_stage_timing(
        stage_timings_sec,
        "delete_relationship_outputs.current_contributions_assertions",
        stage_started,
        items=deleted_count + deleted_edge_count,
    )
    stale_relationship_contribution_count += deleted_count
    stale_relationship_edge_count += deleted_edge_count
    stage_started = start_stage()
    predecessor_deleted_count, predecessor_deleted_edge_count = (
        delete_predecessor_relationship_outputs(
            session,
            tenant_id=tenant_id,
            project_id=mapping.project_id,
            envelope=relationship_projection_envelope,
            mapping_ids=predecessor_relationship_mapping_ids,
            scratch=scratch,
            timings=stage_timings_sec,
            sink=stage_timings_sink,
            progress=progress_callback,
            checkpoint=phase_checkpoint,
        )
    )
    stale_relationship_contribution_count += predecessor_deleted_count
    stale_relationship_edge_count += predecessor_deleted_edge_count
    record_stage_timing(
        stage_timings_sec,
        "delete_relationship_outputs.predecessors",
        stage_started,
        items=predecessor_deleted_count + predecessor_deleted_edge_count,
    )
    stage_started = start_stage()
    legacy_deleted_count = delete_legacy_stale_relationship_edges(
        session,
        datatable=datatable,
        project_id=mapping.project_id,
        tenant_id=tenant_id,
        seen_relationship_keys=(row_result.seen_relationship_keys if scratch is None else set()),
        seen_relationship_ids=(set(row_result.seen_relationship_ids) if scratch is None else set()),
        active_run_id=scratch.run_id if scratch is not None else None,
        active_run_generation=scratch.generation if scratch is not None else None,
        mapping_ids=[mapping.id, *predecessor_relationship_mapping_ids],
        affected_scope=affected_scope,
        progress_callback=progress_callback,
        phase_checkpoint=phase_checkpoint,
    )
    stale_relationship_edge_count += legacy_deleted_count
    record_stage_timing(
        stage_timings_sec,
        "delete_relationship_outputs.legacy_edges",
        stage_started,
        items=legacy_deleted_count,
    )
    return stale_relationship_contribution_count, stale_relationship_edge_count
