"""SQLite fallback for normalized time-series source finalization."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Any

from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.models.tables.tabular_materialization_scratch import TabularMaterializationRunEntity
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.models.tables.tabular_timeseries_sources import (
    EntityTimeSeriesPropertyDefinition,
    EntityTimeSeriesSourceRef,
)
from backend.modules.ontology.tabular_mapping.common import MappingValidation

if TYPE_CHECKING:
    from backend.models.tables.data_tables import DataTable
    from backend.modules.ontology.tabular_mapping.materialization.time_series import (
        TimeSeriesRefStage,
    )


def finalize_sources_sqlite(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    run: TabularOntologyMaterializationRun,
    tenant_id: uuid.UUID | None,
    validation: MappingValidation,
    stage: TimeSeriesRefStage,
    definition_fingerprint: str,
) -> None:
    """Apply the normalized source snapshot without PostgreSQL temp tables."""

    branch_id = current_project_branch_id()
    if stage.sqlite_active_entities is not None:
        active = dict(stage.sqlite_active_entities)
    else:
        # Retain direct callers of this low-level fallback (and tests that
        # construct a minimal stage) by accepting the durable ledger shape too.
        active_rows = session.exec(
            select(TabularMaterializationRunEntity).where(
                TabularMaterializationRunEntity.run_id == run.id,
                TabularMaterializationRunEntity.generation == stage.scratch.generation,
                col(TabularMaterializationRunEntity.identity_filter_key).is_not(None),
                col(TabularMaterializationRunEntity.identity_filter).is_not(None),
            )
        ).all()
        active = {
            (row.entity_id, row.identity_filter_key): row.identity_filter for row in active_rows
        }
    definition_keys = {
        (row.definition_fingerprint, row.property_name)
        for row in session.exec(
            select(EntityTimeSeriesPropertyDefinition)
            .where(
                EntityTimeSeriesPropertyDefinition.mapping_id == mapping.id,
                EntityTimeSeriesPropertyDefinition.project_id == mapping.project_id,
                _sqlite_owned_by_clause(EntityTimeSeriesPropertyDefinition, branch_id),
                (
                    col(EntityTimeSeriesPropertyDefinition.tenant_id).is_(None)
                    if tenant_id is None
                    else col(EntityTimeSeriesPropertyDefinition.tenant_id) == tenant_id
                ),
            )
            .execution_options(include_all_project_branches=True)
        ).all()
    }
    for prop in validation.time_series_properties:
        property_name = str(prop["property"])
        if (definition_fingerprint, property_name) in definition_keys:
            continue
        session.add(
            EntityTimeSeriesPropertyDefinition(
                tenant_id=tenant_id,
                project_id=mapping.project_id,
                project_branch_id=branch_id,
                mapping_id=mapping.id,
                definition_fingerprint=definition_fingerprint,
                property_name=property_name,
                timestamp_column=str(prop["timestamp_column"]),
                value_column=str(prop["value_column"]),
                value_type=str(prop["value_type"]),
                shadow=str(prop.get("shadow") or "latest"),
            )
        )
        definition_keys.add((definition_fingerprint, property_name))
    existing = {
        (row.entity_id, row.identity_filter_key): row
        for row in session.exec(
            select(EntityTimeSeriesSourceRef)
            .where(
                EntityTimeSeriesSourceRef.mapping_id == mapping.id,
                EntityTimeSeriesSourceRef.project_id == mapping.project_id,
                _sqlite_owned_by_clause(EntityTimeSeriesSourceRef, branch_id),
                (
                    col(EntityTimeSeriesSourceRef.tenant_id).is_(None)
                    if tenant_id is None
                    else col(EntityTimeSeriesSourceRef.tenant_id) == tenant_id
                ),
            )
            .execution_options(include_all_project_branches=True)
        ).all()
    }
    for key, identity_filter in active.items():
        row = existing.get(key)
        if row is None:
            session.add(
                EntityTimeSeriesSourceRef(
                    tenant_id=tenant_id,
                    project_id=mapping.project_id,
                    project_branch_id=branch_id,
                    entity_id=key[0],
                    mapping_id=mapping.id,
                    datatable_id=datatable.id,
                    definition_fingerprint=definition_fingerprint,
                    identity_filter_key=key[1],
                    identity_filter=dict(identity_filter or {}),
                )
            )
        else:
            row.datatable_id = datatable.id
            row.definition_fingerprint = definition_fingerprint
            row.identity_filter = dict(identity_filter or {})
    for key, row in existing.items():
        if key not in active:
            session.delete(row)
    session.flush()
    stage.source_count = len(active)


def _sqlite_owned_by_clause(model: Any, branch_id: uuid.UUID | None):
    owner = col(model.project_branch_id)
    if branch_id is None:
        return owner.is_(None)
    return owner == branch_id


__all__ = ["finalize_sources_sqlite"]
