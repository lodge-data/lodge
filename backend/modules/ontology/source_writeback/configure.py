"""Store a mapping's write-back settings after checking them against the project.

``parse_settings`` checks the shape; this checks what the shape names: every
property is one the mapping maps, every source table is a table of the
mapping's project synced from a connection, and every source column is one
of that table's columns. Inside a project branch a Main-owned mapping is
forked first, so the change is a branch change that merge promotes.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session

from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.core.tables.ingestion.column_schema import is_internal_column
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.assets import AssetKind
from backend.modules.ontology.source_writeback.readiness import source_tables, target_read_only
from backend.modules.ontology.source_writeback.settings import (
    SourceWritebackSettingsError,
    parse_settings,
    settings_payload,
)
from backend.modules.project_branches.copy_on_write import ensure_working_copy


def mapped_properties(mapping: TabularOntologyMapping) -> dict[str, str]:
    """Property -> the mapping-table column it is read from."""
    return {
        str(item["property"]): str(item["column"])
        for item in (mapping.mapping_config or {}).get("property_mappings") or []
        if isinstance(item, dict) and item.get("property") and item.get("column")
    }


def _check_against_project(
    session: Session, mapping: TabularOntologyMapping, raw: Any
) -> dict[str, Any]:
    settings = parse_settings(raw)
    mapped = mapped_properties(mapping)
    source_ids = {
        source.datatable_id for item in settings.properties.values() for source in item.sources
    }
    meta = source_tables(session, mapping.project_id, source_ids)
    for name, item in settings.properties.items():
        if name not in mapped:
            raise SourceWritebackSettingsError(
                f"{name!r} is not a property this mapping maps, so it has nothing to write back."
            )
        for source in item.sources:
            table = visible_scoped_row_or_none(session, DataTable, source.datatable_id)
            if table is None or table.project_id != mapping.project_id:
                raise SourceWritebackSettingsError(
                    f"The source table named for {name!r} is not a table of this project."
                )
            if table.connector_config_id is None:
                raise SourceWritebackSettingsError(
                    f"{table.display_name!r} is not synced from a connection; name the synced "
                    f"table {name!r} is read from."
                )
            columns = {
                str(column.get("name"))
                for column in table.columns or []
                if not is_internal_column(str(column.get("name")))
            }
            if source.column not in columns:
                raise SourceWritebackSettingsError(
                    f"{table.display_name!r} has no column {source.column!r}."
                )
            ro = target_read_only(meta.get(source.datatable_id), source.column)
            if ro is not None:
                raise SourceWritebackSettingsError(
                    f"{table.display_name!r}, column {source.column!r} cannot be edited: "
                    f"{ro.reason}"
                )
    return settings_payload(settings)


def set_source_writeback(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
    raw: Any,
    actor_id: uuid.UUID | None,
) -> TabularOntologyMapping:
    """Validate and store ``raw``; return the row that carries it."""
    if mapping.status != "active":
        raise SourceWritebackSettingsError(
            f"Mapping {mapping.name!r} is {mapping.status}; only an active mapping's settings "
            "can change."
        )
    payload = _check_against_project(session, mapping, raw)
    if payload == settings_payload(parse_settings(mapping.source_writeback)):
        return mapping
    mapping = ensure_working_copy(
        session,
        mapping,
        resource_kind=AssetKind.TABULAR_ONTOLOGY_MAPPING.value,
        display_name=mapping.name,
        actor_id=actor_id,
    )
    mapping.source_writeback = payload
    session.add(mapping)
    session.flush()
    return mapping


__all__ = ["mapped_properties", "set_source_writeback"]
