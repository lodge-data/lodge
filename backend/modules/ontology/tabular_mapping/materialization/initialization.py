"""Preflight and run-row initialization for tabular ontology materialization."""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session

from backend.core.ontology.branch_preflight import preflight_branch_writes
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.projection.materialization_semantics import (
    stamp_relationship_semantics,
)
from backend.modules.ontology.tabular_mapping.common import (
    _ONTOLOGY_CONTRACT_MODE_CONTEXT_KEY,
    _ONTOLOGY_CONTRACT_MODE_ENTITIES_ONLY,
    schema_fingerprint,
)

# Every table a materialization writes that the branch guard has an opinion
# about. Over-declaring is not free: Main-only tables would make branch-local
# materialization fail before it begins, so this list contains actual writes.
_MATERIALIZATION_WRITES: tuple[str, ...] = (
    "tabular_ontology_materialization_runs",
    "entity_resolution_contracts",
    "entities",
    "entity_relationships",
    "entity_tabular_contributions",
    "entity_time_series_property_refs",
    "entity_timeseries_property_definitions",
    "entity_timeseries_source_refs",
    "entity_timeseries_source_ref_coverage",
    "ontology_property_values",
    "ontology_property_provenance",
)


def initialize_materialization_context(
    materialization_context: dict[str, Any] | None,
) -> tuple[dict[str, Any], bool]:
    """Copy caller context and resolve whether relationship stages may run."""

    context = dict(materialization_context or {})
    relationships_enabled = (
        str(context.get(_ONTOLOGY_CONTRACT_MODE_CONTEXT_KEY) or "")
        != _ONTOLOGY_CONTRACT_MODE_ENTITIES_ONLY
    )
    return context, relationships_enabled


def initialize_materialization_run(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    tenant_id: uuid.UUID | None,
    actor_id: uuid.UUID | None,
    existing_run: TabularOntologyMaterializationRun | None,
) -> TabularOntologyMaterializationRun:
    """Validate the write scope and return the durable run row to execute."""

    preflight_branch_writes(
        operation="Tabular ontology materialization",
        writes=_MATERIALIZATION_WRITES,
    )
    if existing_run is not None:
        # The async API already created the queued row the client polls.
        existing_run.execution_options = stamp_relationship_semantics(
            existing_run.execution_options, mapping
        )
        session.add(existing_run)
        return existing_run

    run = TabularOntologyMaterializationRun(
        tenant_id=tenant_id,
        project_id=mapping.project_id,
        datatable_id=mapping.datatable_id,
        mapping_id=mapping.id,
        source_transaction_id=datatable.live_transaction_id,
        schema_fingerprint=schema_fingerprint(datatable),
        status="running",
        actor_id=actor_id,
        execution_options=stamp_relationship_semantics(None, mapping),
    )
    session.add(run)
    session.flush()
    return run


__all__ = ["initialize_materialization_context", "initialize_materialization_run"]
