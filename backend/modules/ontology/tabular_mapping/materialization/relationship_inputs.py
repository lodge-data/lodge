"""Load relationship contribution and target state for materialization."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

from sqlmodel import Session

from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.relationship_contributions.scope_exists import (
    relationship_contribution_scope_exists,
)
from backend.modules.ontology.tabular_mapping.common import MappingValidation
from backend.modules.ontology.tabular_mapping.materialization import (
    relationship_contribution_cache,
)
from backend.modules.ontology.tabular_mapping.materialization.progress import (
    ProgressCallback,
    record_stage_timing,
    report_progress,
    start_stage,
)
from backend.modules.ontology.tabular_mapping.materialization.row_source import (
    RowSource,
)
from backend.modules.ontology.tabular_mapping.materialization.run_scratch import RunScratch
from backend.modules.ontology.tabular_mapping.materialization.targets import (
    _prepare_relationship_target_resolvers,
)


def load_relationship_inputs(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    projection_envelope: Any,
    validation: MappingValidation,
    rows: RowSource,
    relationships_enabled: bool,
    stage_timings_sec: dict[str, float],
    reuse_direct_target_windows: bool = False,
    run: TabularOntologyMaterializationRun | None = None,
    source_mapping: TabularOntologyMapping | None = None,
    source_datatable: DataTable | None = None,
    scratch: RunScratch | None = None,
    phase_checkpoint: Callable[[], None] | None = None,
    progress_callback: ProgressCallback | None = None,
) -> tuple[relationship_contribution_cache.RelationshipContributionIdCache, list[Any]]:
    """Load existing contribution IDs and relationship target resolvers."""

    report_progress(progress_callback, "checking_relationship_evidence", 0, None)
    stage_started = start_stage()
    scope_exists = relationship_contribution_scope_exists(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        projection_envelope=projection_envelope,
    )
    record_stage_timing(stage_timings_sec, "relationship_scope_check", stage_started, items=1)

    stage_started = start_stage()
    contribution_ids = relationship_contribution_cache.RelationshipContributionIdCache(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        projection_envelope=projection_envelope,
        scope_exists=scope_exists,
    )
    record_stage_timing(
        stage_timings_sec,
        "relationship_contribution_ids",
        stage_started,
        items=len(contribution_ids),
    )

    report_progress(progress_callback, "loading_relationship_targets", 0, None)
    stage_started = start_stage()
    target_resolvers = (
        _prepare_relationship_target_resolvers(
            session,
            project_id=project_id,
            tenant_id=tenant_id,
            validation=validation,
            rows=rows,
            preload_direct_targets=not reuse_direct_target_windows,
            run=run,
            source_mapping=source_mapping,
            source_datatable=source_datatable,
            scratch=scratch,
            phase_checkpoint=phase_checkpoint,
        )
        if relationships_enabled
        else []
    )
    record_stage_timing(
        stage_timings_sec,
        "relationship_target_resolvers",
        stage_started,
        items=len(target_resolvers),
    )
    return contribution_ids, target_resolvers


__all__ = ["load_relationship_inputs"]
