"""Shared real-asset lane helpers for ontology stress fixtures.

Both the semantic fact-lift lane and the asset-boundary lane ingest real
DataTables and project them through ``materialize_tabular_ontology_mapping``;
these helpers keep that table/mapping/materialization protocol in one place.
"""

from __future__ import annotations

import uuid
from typing import Any

import pandas as pd
from sqlmodel import Session

from backend.core.tables.ingestion.core import create_table_from_dataframe
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.tabular_mapping import (
    materialize_tabular_ontology_mapping,
    schema_fingerprint,
)


def create_stress_dataframe_table(
    session: Session,
    *,
    project: Project,
    display_name: str,
    source: str,
    source_path: str,
    pk_columns: list[str],
    df: pd.DataFrame,
) -> DataTable:
    datatable = create_table_from_dataframe(
        session,
        project_id=project.id,
        display_name=display_name,
        df=df,
        source_filename=f"{display_name}.jsonl",
        source_path=source_path,
        materialization_context={"source": source, "source_path": source_path},
    )
    datatable.tenant_id = project.tenant_id
    datatable.pk_columns = pk_columns
    session.add(datatable)
    session.commit()
    session.refresh(datatable)
    return datatable


def create_lane_mapping(
    session: Session,
    *,
    project: Project,
    datatable: DataTable,
    name: str,
    config: dict[str, Any],
) -> TabularOntologyMapping:
    mapping_config = {**config, "schema_fingerprint": schema_fingerprint(datatable)}
    mapping = TabularOntologyMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=datatable.id,
        version=1,
        status="active",
        name=name,
        schema_fingerprint=schema_fingerprint(datatable),
        mapping_config=mapping_config,
    )
    session.add(mapping)
    session.flush()
    return mapping


def materialize_lane_mapping(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    tenant_id: uuid.UUID | None,
    source: str,
    failure_label: str,
) -> TabularOntologyMaterializationRun:
    project = session.get(Project, mapping.project_id)
    if project is None:
        raise ValueError("project not found")
    run = materialize_tabular_ontology_mapping(
        session,
        mapping=mapping,
        datatable=datatable,
        tenant_id=tenant_id,
        # Lineage and source writes belong to a person; the fixture's is the owner.
        actor_id=project.owner_id,
        materialization_context={"source": source, "batch_materialization": True},
    )
    if run.status != "completed" or run.failed_row_count:
        raise RuntimeError(
            f"{failure_label} materialization failed for mapping {mapping.id}: "
            f"status={run.status} failed_rows={run.failed_row_count} "
            f"failures={run.failures[:3]}"
        )
    return run


__all__ = [
    "create_lane_mapping",
    "create_stress_dataframe_table",
    "materialize_lane_mapping",
]
