"""Source-row identity repair helpers for tabular ontology refreshes."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlmodel import Session, col, select

from backend.core.tables.ingestion.core import INTERNAL_ROW_ID_COLUMN
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.identity_resolution.source_contracts.source_contracts import (
    is_row_or_fact_entity_type,
)
from backend.modules.ontology.tabular_mapping.lineage import (
    current_reference_ids,
    mapping_dependency_ids,
)

SOURCE_ROW_IDENTITY_REPAIR_REASON = "source_row_identity_disambiguator"
_DUPLICATE_IDENTITY_FAILURE_PREFIX = (
    "row_per_entity mappings for row/fact entity types require identity_columns"
)


def try_source_row_identity_repair(
    session: Session,
    *,
    project: Project,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    run: TabularOntologyMaterializationRun,
    actor_id: uuid.UUID | None,
) -> dict[str, Any] | None:
    """Append the durable source row id when a row/fact mapping needs row identity."""

    failure = _first_failure_message(run)
    duplicate_identity_failure = failure.startswith(_DUPLICATE_IDENTITY_FAILURE_PREFIX)
    composite_width_failure = "cannot exceed 8 components" in failure
    if not duplicate_identity_failure and not composite_width_failure:
        return None
    config = dict(mapping.mapping_config or {})
    if str(config.get("aggregation") or "row_per_entity") != "row_per_entity":
        return None
    entity_type = str(config.get("entity_type") or "").strip()
    if not is_row_or_fact_entity_type(entity_type):
        return None
    identity_columns = [str(item) for item in config.get("identity_columns") or []]
    if INTERNAL_ROW_ID_COLUMN in identity_columns:
        if not composite_width_failure:
            return None
        repaired_config = {
            **config,
            "identity_resolution": _collapse_identity_resolution_to_identity_columns(
                config.get("identity_resolution"),
                mapping_id=mapping.id,
                actor_id=actor_id,
                reason="source_row_identity_composite_width_repair",
            ),
        }
        mapping.mapping_config = repaired_config
        session.add(mapping)
        session.flush()
        return {
            "kind": "source_row_identity_composite_width_repair",
            "mapping_id": str(mapping.id),
            "datatable_id": str(datatable.id),
            "identity_columns": identity_columns,
            "failed_run_id": str(run.id),
        }
    if INTERNAL_ROW_ID_COLUMN not in _datatable_column_names(datatable):
        return None
    if _mapping_is_relationship_target(
        session,
        project=project,
        mapping_id=mapping.id,
    ):
        return None

    repaired_identity_columns = [*identity_columns, INTERNAL_ROW_ID_COLUMN]
    repaired_config = {
        **config,
        "identity_columns": repaired_identity_columns,
        "identity_resolution": _repair_identity_resolution_with_row_id(
            config.get("identity_resolution"),
            mapping_id=mapping.id,
            actor_id=actor_id,
        ),
    }
    mapping.mapping_config = repaired_config
    session.add(mapping)
    session.flush()
    return {
        "kind": SOURCE_ROW_IDENTITY_REPAIR_REASON,
        "mapping_id": str(mapping.id),
        "datatable_id": str(datatable.id),
        "added_identity_column": INTERNAL_ROW_ID_COLUMN,
        "previous_identity_columns": identity_columns,
        "identity_columns": repaired_identity_columns,
        "failed_run_id": str(run.id),
    }


def _repair_identity_resolution_with_row_id(
    raw: Any,
    *,
    mapping_id: uuid.UUID,
    actor_id: uuid.UUID | None,
) -> dict[str, Any]:
    definition: dict[str, Any] = (
        dict(raw) if isinstance(raw, dict) else {"composite_from_identity_columns": True}
    )
    raw_keys = definition.get("composite_keys")
    if isinstance(raw_keys, list) and raw_keys:
        if _adding_row_id_would_exceed_component_limit(raw_keys):
            return _collapse_identity_resolution_to_identity_columns(
                definition,
                mapping_id=mapping_id,
                actor_id=actor_id,
                reason="source_row_identity_composite_width_repair",
            )
        repaired_keys: list[dict[str, Any]] = []
        for raw_key in raw_keys:
            if not isinstance(raw_key, dict):
                repaired_keys.append(raw_key)
                continue
            key = dict(raw_key)
            components = list(key.get("components") or [])
            component = {
                "kind": "property",
                "path": ["_tabular", "identity", INTERNAL_ROW_ID_COLUMN],
            }
            if component not in components:
                key["components"] = [*components, component]
            repaired_keys.append(key)
        definition["composite_keys"] = repaired_keys
    else:
        definition["composite_from_identity_columns"] = True
    history = list(definition.get("repair_history") or [])
    history.append(
        {
            "kind": SOURCE_ROW_IDENTITY_REPAIR_REASON,
            "mapping_id": str(mapping_id),
            "identity_column": INTERNAL_ROW_ID_COLUMN,
            "actor_id": str(actor_id) if actor_id else None,
            "created_at": datetime.now(UTC).isoformat(),
        }
    )
    definition["repair_history"] = history[-20:]
    return definition


def _adding_row_id_would_exceed_component_limit(raw_keys: list[Any]) -> bool:
    row_id_component = {
        "kind": "property",
        "path": ["_tabular", "identity", INTERNAL_ROW_ID_COLUMN],
    }
    for raw_key in raw_keys:
        if not isinstance(raw_key, dict):
            continue
        components = list(raw_key.get("components") or [])
        if row_id_component in components:
            continue
        if len(components) >= 8:
            return True
    return False


def _collapse_identity_resolution_to_identity_columns(
    raw: Any,
    *,
    mapping_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    reason: str,
) -> dict[str, Any]:
    definition: dict[str, Any] = dict(raw) if isinstance(raw, dict) else {}
    definition.pop("composite_keys", None)
    definition["composite_from_identity_columns"] = True
    history = list(definition.get("repair_history") or [])
    history.append(
        {
            "kind": reason,
            "mapping_id": str(mapping_id),
            "identity_column": INTERNAL_ROW_ID_COLUMN,
            "actor_id": str(actor_id) if actor_id else None,
            "created_at": datetime.now(UTC).isoformat(),
        }
    )
    definition["repair_history"] = history[-20:]
    return definition


def _first_failure_message(run: TabularOntologyMaterializationRun) -> str:
    failures = run.failures or []
    if not failures:
        return ""
    first = failures[0]
    if not isinstance(first, dict):
        return ""
    return str(first.get("error") or "")


def _datatable_column_names(datatable: DataTable) -> set[str]:
    return {
        str(column.get("name"))
        for column in datatable.columns or []
        if isinstance(column, dict) and isinstance(column.get("name"), str)
    }


def _mapping_is_relationship_target(
    session: Session,
    *,
    project: Project,
    mapping_id: uuid.UUID,
) -> bool:
    stmt = (
        select(TabularOntologyMapping)
        .where(col(TabularOntologyMapping.project_id) == project.id)
        .where(col(TabularOntologyMapping.status) == "active")
    )
    if project.tenant_id is None:
        stmt = stmt.where(col(TabularOntologyMapping.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(TabularOntologyMapping.tenant_id) == project.tenant_id)
    # A stored reference to an earlier version targets this mapping now.
    stored = [
        reference
        for mapping in session.scalars(stmt).all()
        if mapping.id != mapping_id
        for reference in mapping_dependency_ids(mapping.mapping_config or {})
    ]
    current_targets = current_reference_ids(
        session, stored, project_id=project.id, tenant_id=project.tenant_id
    )
    return mapping_id in current_targets.values()


__all__ = [
    "SOURCE_ROW_IDENTITY_REPAIR_REASON",
    "try_source_row_identity_repair",
]
