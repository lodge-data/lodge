"""Pipeline and mapping projection helpers for admin connector previews."""

from __future__ import annotations

import uuid
from typing import Optional

from sqlmodel import Session, col, select

from backend.api.admin_connector_preview.contracts import (
    PredictedTable,
    PreviewRequest,
    TriggeredMapping,
    TriggeredPipeline,
)
from backend.models.pipelines import (
    ManagedPipelineDefinition,
    ManagedPipelineTrigger,
)
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping


def _triggered_pipelines(
    session: Session, body: PreviewRequest, *, project_id: uuid.UUID
) -> list[TriggeredPipeline]:
    if body.connector_id is None:
        return []
    trigger_rows = session.exec(
        select(ManagedPipelineTrigger).where(
            ManagedPipelineTrigger.trigger_type == "connector_completion"
        )
    ).all()
    matching = [
        row
        for row in trigger_rows
        if isinstance(row.config, dict)
        and str(row.config.get("connector_id")) == str(body.connector_id)
    ]
    if not matching:
        return []
    definition_ids = {row.definition_id for row in matching}
    definitions = session.exec(
        select(ManagedPipelineDefinition)
        .where(col(ManagedPipelineDefinition.id).in_(definition_ids))
        .where(ManagedPipelineDefinition.project_id == project_id)
    ).all()
    by_id = {d.id: d for d in definitions}
    return [
        TriggeredPipeline(
            definition_id=row.definition_id,
            name=by_id[row.definition_id].name if row.definition_id in by_id else "",
            trigger_id=row.id,
            trigger_enabled=row.enabled,
            freshness_policy=by_id[row.definition_id].freshness_policy or {},
        )
        for row in matching
        if row.definition_id in by_id
    ]


def _triggered_mappings(
    session: Session,
    *,
    predicted: Optional[list[PredictedTable]],
    project_id: uuid.UUID,
) -> list[TriggeredMapping]:
    if not predicted:
        return []
    table_names = [p.name for p in predicted]
    if not table_names:
        return []
    table_rows = session.exec(
        select(DataTable).where(
            DataTable.project_id == project_id,
            col(DataTable.display_name).in_(table_names),
        )
    ).all()
    if not table_rows:
        return []
    table_id_to_name = {row.id: row.display_name for row in table_rows}
    mapping_rows = session.exec(
        select(TabularOntologyMapping)
        .where(TabularOntologyMapping.project_id == project_id)
        .where(TabularOntologyMapping.status == "active")
        .where(col(TabularOntologyMapping.datatable_id).in_(table_id_to_name.keys()))
    ).all()
    triggered: list[TriggeredMapping] = []
    for mapping in mapping_rows:
        entity_type = (mapping.mapping_config or {}).get("entity_type")
        triggered.append(
            TriggeredMapping(
                mapping_id=mapping.id,
                datatable_name=table_id_to_name.get(mapping.datatable_id, ""),
                entity_type=entity_type if isinstance(entity_type, str) else None,
                status=mapping.status,
            )
        )
    return triggered
