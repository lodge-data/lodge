"""Fresh transaction, schema, and mapping identity for durable join matches."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from types import SimpleNamespace
from typing import Any

from sqlalchemy import select
from sqlmodel import Session, col

from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.tabular_mapping.common import (
    MappingValidationError,
    _ensure_same_tabular_scope,
    _json_hash,
)
from backend.modules.ontology.tabular_mapping.foreign_targets import (
    ensure_target_project_in_tenant,
    foreign_target_project,
)
from backend.modules.ontology.tabular_mapping.materialization.row_source import RowSource


def join_match_context_fingerprint(
    session: Session,
    *,
    source_mapping: TabularOntologyMapping,
    source_datatable: DataTable,
    target_mappings: Sequence[tuple[int, TabularOntologyMapping]],
    relationships: dict[int, dict[str, Any]],
    rows: RowSource,
    pinned_join_snapshots: dict[str, str | None] | None = None,
) -> str:
    table_ids = {source_datatable.id}
    table_ids.update(uuid.UUID(str(rel["join_table_id"])) for rel in relationships.values())
    table_rows = [
        SimpleNamespace(**row)
        for row in session.execute(
            select(
                col(DataTable.id),
                col(DataTable.project_id),
                col(DataTable.tenant_id),
                col(DataTable.project_branch_id),
                col(DataTable.live_transaction_id),
                col(DataTable.archived_parquet_key),
                col(DataTable.archived_at),
                col(DataTable.row_count),
                col(DataTable.columns),
                col(DataTable.pk_columns),
                col(DataTable.schema_overrides),
            ).where(
                col(DataTable.id).in_(table_ids),
                col(DataTable.project_id) == source_mapping.project_id,
                col(DataTable.tenant_id).is_not_distinct_from(source_mapping.tenant_id),
            )
        ).mappings()
    ]
    tables = {row.id: row for row in table_rows}
    missing = table_ids - tables.keys()
    if missing:
        raise MappingValidationError(
            f"relationship join table {str(sorted(missing, key=str)[0])!r} was not found"
        )
    source_row = tables[source_datatable.id]
    for table_id in table_ids - {source_datatable.id}:
        table = tables[table_id]
        if table.archived_at is not None:
            raise MappingValidationError(f"relationship join table {str(table_id)!r} was not found")
        _ensure_same_tabular_scope(
            source_project_id=source_row.project_id,
            source_tenant_id=source_row.tenant_id,
            target_project_id=table.project_id,
            target_tenant_id=table.tenant_id,
            label="relationship join table",
        )
    _require_pinned_snapshot(
        label="source table",
        actual=rows.snapshot_token,
        expected=_table_snapshot_token(source_row),
    )
    if pinned_join_snapshots is not None:
        for table_id in table_ids - {source_datatable.id}:
            _require_pinned_snapshot(
                label=f"relationship join table {table_id}",
                actual=pinned_join_snapshots.get(str(table_id)),
                expected=_table_snapshot_token(tables[table_id]),
            )

    mapping_ids = {source_mapping.id, *(mapping.id for _, mapping in target_mappings)}
    mapping_rows = [
        SimpleNamespace(**row)
        for row in session.execute(
            select(
                col(TabularOntologyMapping.id),
                col(TabularOntologyMapping.project_id),
                col(TabularOntologyMapping.tenant_id),
                col(TabularOntologyMapping.project_branch_id),
                col(TabularOntologyMapping.datatable_id),
                col(TabularOntologyMapping.version),
                col(TabularOntologyMapping.status),
                col(TabularOntologyMapping.schema_fingerprint),
                col(TabularOntologyMapping.mapping_config),
            ).where(
                col(TabularOntologyMapping.id).in_(mapping_ids),
                col(TabularOntologyMapping.tenant_id).is_not_distinct_from(
                    source_mapping.tenant_id
                ),
            )
        ).mappings()
    ]
    if len(mapping_rows) != len(mapping_ids):
        raise MappingValidationError("relationship target mapping changed during preparation")
    mappings = {mapping.id: mapping for mapping in mapping_rows}
    source_row_mapping = mappings[source_mapping.id]
    if source_row_mapping.status != "active":
        raise MappingValidationError(f"Source mapping {source_mapping.id} is not active.")
    _ensure_same_tabular_scope(
        source_project_id=source_row_mapping.project_id,
        source_tenant_id=source_row_mapping.tenant_id,
        target_project_id=source_row.project_id,
        target_tenant_id=source_row.tenant_id,
        label="Source DataTable",
    )
    for ordinal, target_mapping in target_mappings:
        target = mappings[target_mapping.id]
        if target.status != "active":
            raise MappingValidationError(f"Target mapping {target_mapping.id} is not active.")
        foreign = foreign_target_project(relationships[ordinal], source_row_mapping.project_id)
        if target.project_id != (foreign or source_row_mapping.project_id):
            raise MappingValidationError("Target mapping changed project during preparation")
        if foreign is not None:
            ensure_target_project_in_tenant(
                session,
                source_project_id=source_row_mapping.project_id,
                target_project_id=foreign,
                label="Target mapping",
            )
        else:
            _ensure_same_tabular_scope(
                source_project_id=source_row_mapping.project_id,
                source_tenant_id=source_row_mapping.tenant_id,
                target_project_id=target.project_id,
                target_tenant_id=target.tenant_id,
                label="Target mapping",
            )
    return _json_hash(
        {
            "format": 2,
            "source_count": rows.count,
            "source_columns": rows.columns,
            "relationships": [
                {"ordinal": ordinal, "config": relationships[ordinal]}
                for ordinal in sorted(relationships)
            ],
            "target_mappings": [
                {"ordinal": ordinal, "mapping_id": str(mapping.id)}
                for ordinal, mapping in target_mappings
            ],
            "tables": [_table_payload(table) for table in sorted(table_rows, key=_row_id)],
            "mappings": [
                _mapping_payload(mapping) for mapping in sorted(mapping_rows, key=_row_id)
            ],
        }
    )


def require_unchanged_join_match_context(
    session: Session, *, expected: str, **context: Any
) -> None:
    if join_match_context_fingerprint(session, **context) != expected:
        raise MappingValidationError(
            "source or relationship join configuration changed during preparation; retry the run"
        )


def _row_id(row: Any) -> str:
    return str(row.id)


def _table_payload(table: Any) -> dict[str, Any]:
    return {
        "id": str(table.id),
        "project_id": str(table.project_id),
        "tenant_id": None if table.tenant_id is None else str(table.tenant_id),
        "branch_id": None if table.project_branch_id is None else str(table.project_branch_id),
        "live_transaction_id": (
            None if table.live_transaction_id is None else str(table.live_transaction_id)
        ),
        "archived_parquet_key": table.archived_parquet_key,
        "row_count": table.row_count,
        "columns": table.columns or [],
        "pk_columns": table.pk_columns or [],
        "schema_overrides": table.schema_overrides or {},
    }


def _table_snapshot_token(table: Any) -> str | None:
    if table.live_transaction_id is not None:
        return f"transaction:{table.live_transaction_id}"
    if table.archived_parquet_key:
        return f"archive:{table.archived_parquet_key}"
    return None


def _require_pinned_snapshot(*, label: str, actual: str | None, expected: str | None) -> None:
    if actual is None or actual != expected:
        raise MappingValidationError(
            f"{label} changed after its row stream opened; retry the materialization"
        )


def _mapping_payload(mapping: Any) -> dict[str, Any]:
    return {
        "id": str(mapping.id),
        "project_id": str(mapping.project_id),
        "tenant_id": None if mapping.tenant_id is None else str(mapping.tenant_id),
        "branch_id": (
            None if mapping.project_branch_id is None else str(mapping.project_branch_id)
        ),
        "datatable_id": str(mapping.datatable_id),
        "version": mapping.version,
        "status": mapping.status,
        "schema_fingerprint": mapping.schema_fingerprint,
        "mapping_config": mapping.mapping_config,
    }


__all__ = ["join_match_context_fingerprint", "require_unchanged_join_match_context"]
