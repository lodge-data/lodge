"""Resolve an approved mapping when its source table is forked on a branch."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import branch_scope_clause, current_project_branch_id
from backend.core.ontology.branch_visibility import is_owned_by
from backend.core.tables.ingestion.column_schema import is_internal_column
from backend.models.project_branches import ProjectBranchChange
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.managed_pipelines.service import ManagedPipelineValidationError
from backend.modules.ontology.observations.positional import active_mapping
from backend.modules.ontology.tabular_mapping.common import MappingValidationError, _json_hash
from backend.modules.ontology.tabular_mapping.replacement import REPLACES_MAPPING_ID_KEY
from backend.modules.ontology.tabular_mapping.service import create_manual_tabular_mapping


def _fork_change(session: Session, table: DataTable, *, lock: bool):
    branch = current_project_branch_id()
    if branch is None or not is_owned_by(table, branch, session):
        return None
    statement = (
        select(ProjectBranchChange)
        .where(ProjectBranchChange.branch_id == branch)
        .where(ProjectBranchChange.project_id == table.project_id)
        .where(ProjectBranchChange.resource_kind == "datatable")
        .where(ProjectBranchChange.resource_id == table.id)
    )
    if lock:
        statement = statement.with_for_update()
    change = session.exec(statement).first()
    if change is None or change.logical_resource_id == table.id or change.change_type == "deleted":
        return None
    return change


def _logical_mapping(session: Session, table: DataTable, change) -> TabularOntologyMapping | None:
    return session.exec(
        select(TabularOntologyMapping)
        .where(TabularOntologyMapping.project_id == table.project_id)
        .where(TabularOntologyMapping.tenant_id == table.tenant_id)
        .where(TabularOntologyMapping.datatable_id == change.logical_resource_id)
        .where(TabularOntologyMapping.status == "active")
        .where(branch_scope_clause(TabularOntologyMapping))
        .order_by(col(TabularOntologyMapping.version).desc())
    ).first()


def find_active_mapping(session: Session, table: DataTable) -> TabularOntologyMapping | None:
    """Find the branch mapping, including one still attached to its logical table."""
    mapping = active_mapping(session, table)
    if mapping is not None:
        return mapping
    change = _fork_change(session, table, lock=False)
    return _logical_mapping(session, table, change) if change is not None else None


def _public_columns(columns: Any) -> list[Any]:
    if not isinstance(columns, list):
        raise ManagedPipelineValidationError("The approved table schema cannot be verified")
    if any(
        not isinstance(column, dict) or not isinstance(column.get("name"), str)
        for column in columns
    ):
        raise ManagedPipelineValidationError("The approved table schema cannot be verified")
    return [column for column in columns if not is_internal_column(column["name"])]


def _verify_approved_schema(table: DataTable, change, mapping: TabularOntologyMapping) -> None:
    snapshot = (change.details or {}).get("base_snapshot")
    required = {"columns", "pk_columns", "schema_overrides"}
    if not isinstance(snapshot, dict) or not required <= snapshot.keys():
        raise ManagedPipelineValidationError("The approved table schema cannot be verified")
    original = {
        "datatable_id": str(change.logical_resource_id),
        "columns": snapshot["columns"] or [],
        "pk_columns": snapshot["pk_columns"] or [],
        "schema_overrides": snapshot["schema_overrides"] or {},
    }
    if (
        _json_hash(original) != mapping.schema_fingerprint
        or _public_columns(original["columns"]) != _public_columns(table.columns or [])
        or original["pk_columns"] != (table.pk_columns or [])
        or original["schema_overrides"] != (table.schema_overrides or {})
    ):
        raise ManagedPipelineValidationError(
            "The table schema changed after its mapping was approved; review the mapping first"
        )


def mapping_for_application(
    session: Session, table: DataTable, *, actor_id: UUID | None
) -> TabularOntologyMapping | None:
    """Create an audited, identical successor on the branch copy when necessary."""
    mapping = active_mapping(session, table)
    if mapping is not None:
        return mapping
    change = _fork_change(session, table, lock=True)
    if change is None:
        return None
    # The first caller may have created it while this caller waited for the lock.
    mapping = active_mapping(session, table)
    if mapping is not None:
        return mapping
    mapping = _logical_mapping(session, table, change)
    if mapping is None:
        return None
    _verify_approved_schema(table, change, mapping)
    config = dict(mapping.mapping_config or {})
    config[REPLACES_MAPPING_ID_KEY] = str(mapping.id)
    try:
        return create_manual_tabular_mapping(
            session,
            datatable=table,
            project_id=table.project_id,
            tenant_id=table.tenant_id,
            actor_id=actor_id,
            mapping_config=config,
            title=f"{table.display_name} branch mapping",
            proposed_by="system",
        )
    except MappingValidationError as exc:
        raise ManagedPipelineValidationError(str(exc)) from exc
