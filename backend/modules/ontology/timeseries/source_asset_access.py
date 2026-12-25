"""Govern source tables and mappings before using materialized time series."""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass

from sqlalchemy import literal_column, select
from sqlmodel import Session, col

from backend.core.tables.access.governor import ReadGovernor
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.timeseries.summary_projection_wait import unavailable_error
from backend.modules.permissions.data_access.record_admission import (
    assert_governed,
    operation_denials,
)
from backend.modules.permissions.data_access.rules import AccessOperation


@dataclass(frozen=True)
class SourceAssetAccess:
    tables: frozenset[uuid.UUID]
    mappings: frozenset[uuid.UUID]
    hidden_columns: dict[uuid.UUID, set[str]]


def source_asset_access(
    session: Session,
    *,
    project_id: uuid.UUID,
    table_ids: Iterable[uuid.UUID],
    mapping_ids: Iterable[uuid.UUID],
    operation: AccessOperation,
) -> SourceAssetAccess:
    assert_governed(session)
    tables = session.execute(
        select(
            DataTable,
            literal_column("COALESCE(data_tables.row_authentication_required, false)").label(
                "row_authentication_required"
            ),
        )
        .where(col(DataTable.id).in_(set(table_ids)))
        .execution_options(populate_existing=True)
    ).all()
    mappings = (
        session.execute(
            select(TabularOntologyMapping)
            .where(col(TabularOntologyMapping.id).in_(set(mapping_ids)))
            .execution_options(populate_existing=True)
        )
        .scalars()
        .all()
    )
    by_table = {table.id: table for table, _ in tables if table.project_id == project_id}
    row_auth = {table.id: required for table, required in tables}
    by_mapping = {mapping.id: mapping for mapping in mappings if mapping.project_id == project_id}
    table_denials = operation_denials(session, project_id, AssetKind.DATATABLE, by_table, operation)
    mapping_denials = operation_denials(
        session, project_id, AssetKind.TABULAR_ONTOLOGY_MAPPING, by_mapping, operation
    )
    admitted_mappings = {
        mapping for mapping in by_mapping if "" not in mapping_denials.get(mapping, ())
    }
    mapped_tables = {by_mapping[mapping].datatable_id for mapping in admitted_mappings}
    admitted_tables = [
        table
        for table in by_table.values()
        if table.id in mapped_tables and "" not in table_denials.get(table.id, ())
    ]
    # A field restriction on mapping metadata has no proven series-level projection.
    if any(mapping_denials.get(mapping) for mapping in admitted_mappings):
        raise unavailable_error()
    for table in admitted_tables:
        columns = table.columns
        if not isinstance(columns, list) or any(
            not isinstance(column, dict) or not column.get("name") for column in columns
        ):
            raise unavailable_error()
        physical = {str(column["name"]).casefold() for column in columns}
        if row_auth[table.id] or physical & {"__lodge_access_sources", "__lodge_access_tuple"}:
            # Packed arrays do not retain row permissions; never treat them as open.
            raise unavailable_error()
    governors = ReadGovernor.for_tables(session, admitted_tables)
    return SourceAssetAccess(
        frozenset(table.id for table in admitted_tables),
        frozenset(admitted_mappings),
        {
            table.id: set(governors[table.id].hidden_columns)
            | {name.casefold() for name in table_denials.get(table.id, ()) if name}
            for table in admitted_tables
        },
    )
