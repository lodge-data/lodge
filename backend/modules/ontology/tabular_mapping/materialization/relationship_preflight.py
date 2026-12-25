"""Relationship readiness checks performed before materialization writes."""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session

from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
from backend.modules.ontology.tabular_mapping.materialization.foreign_target_access import (
    ForeignTargetAccessCache,
)
from backend.modules.ontology.tabular_mapping.materialization.prepare import (
    missing_relationship_targets_message,
)
from backend.modules.ontology.tabular_mapping.materialization.progress import (
    record_stage_timing,
    start_stage,
)
from backend.modules.ontology.tabular_mapping.materialization.provenance import _fail_run
from backend.modules.ontology.tabular_mapping.materialization.row_source import (
    RowSource,
)
from backend.modules.ontology.tabular_mapping.materialization.targets import (
    _relationship_targets_without_materialized_entities,
)
from backend.modules.ontology.tabular_mapping.materialization.terminal_state import (
    MaterializationTerminalState,
)


def relationship_preflight_failure(
    session: Session,
    *,
    run: TabularOntologyMaterializationRun,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    mapping_id: uuid.UUID,
    validation: Any,
    rows: RowSource,
    relationships_enabled: bool,
    stage_timings_sec: dict[str, float],
    deferred_terminal_state: MaterializationTerminalState | None,
) -> TabularOntologyMaterializationRun | None:
    """Fail the run when relationship targets have not been materialized."""

    if not (relationships_enabled and validation.relationship_mappings and rows):
        return None
    stage_started = start_stage()
    missing_targets = _relationship_targets_without_materialized_entities(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        validation=validation,
        mapping_id=mapping_id,
        foreign_access=ForeignTargetAccessCache.for_mapping_id(
            session, mapping_id=mapping_id, run=run
        ),
    )
    record_stage_timing(
        stage_timings_sec, "relationship_target_check", stage_started, items=len(missing_targets)
    )
    if not missing_targets:
        return None
    return _fail_run(
        session,
        run,
        missing_relationship_targets_message(missing_targets),
        deferred_terminal_state=deferred_terminal_state,
    )


__all__ = ["relationship_preflight_failure"]
