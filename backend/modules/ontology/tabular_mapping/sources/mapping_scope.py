"""Mapping scopes for tabular source health repair."""

from __future__ import annotations

from sqlmodel import Session, col, select

from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.tabular_mapping.sources.health_constants import (
    SOURCE_HEALTH_METADATA_KEY,
)


def source_repair_mapping_rows(
    session: Session,
    *,
    project: Project,
    include_deactivated_unreadable: bool = False,
) -> list[tuple[TabularOntologyMapping, DataTable]]:
    """Return mapping rows whose source snapshots can be repaired.

    Active mappings are always included. When requested, the latest inactive
    mapping for a DataTable is included only if it was deactivated by the
    source-health guard and no active replacement exists.
    """

    active_rows = _active_mapping_rows(session, project=project)
    if not include_deactivated_unreadable:
        return active_rows

    active_datatable_ids = {mapping.datatable_id for mapping, _datatable in active_rows}
    rows = list(active_rows)
    seen_inactive_datatable_ids: set = set()
    for mapping, datatable in _inactive_mapping_rows(session, project=project):
        if mapping.datatable_id in active_datatable_ids:
            continue
        if mapping.datatable_id in seen_inactive_datatable_ids:
            continue
        seen_inactive_datatable_ids.add(mapping.datatable_id)
        if is_deactivated_unreadable_mapping(mapping):
            rows.append((mapping, datatable))
    return rows


def _active_mapping_rows(
    session: Session,
    *,
    project: Project,
) -> list[tuple[TabularOntologyMapping, DataTable]]:
    stmt = (
        select(TabularOntologyMapping, DataTable)
        .join(DataTable, col(TabularOntologyMapping.datatable_id) == col(DataTable.id))
        .where(col(TabularOntologyMapping.project_id) == project.id)
        .where(col(TabularOntologyMapping.status) == "active")
        .where(col(DataTable.archived_at).is_(None))
        .order_by(col(TabularOntologyMapping.approved_at).asc(), col(TabularOntologyMapping.id))
    )
    stmt = _tenant_filter(stmt, project=project)
    return list(session.exec(stmt).all())


def _inactive_mapping_rows(
    session: Session,
    *,
    project: Project,
) -> list[tuple[TabularOntologyMapping, DataTable]]:
    stmt = (
        select(TabularOntologyMapping, DataTable)
        .join(DataTable, col(TabularOntologyMapping.datatable_id) == col(DataTable.id))
        .where(col(TabularOntologyMapping.project_id) == project.id)
        .where(col(TabularOntologyMapping.status) != "active")
        .where(col(DataTable.archived_at).is_(None))
        .order_by(
            col(TabularOntologyMapping.datatable_id),
            col(TabularOntologyMapping.version).desc(),
            col(TabularOntologyMapping.id).desc(),
        )
    )
    stmt = _tenant_filter(stmt, project=project)
    return list(session.exec(stmt).all())


def _tenant_filter(stmt, *, project: Project):
    if project.tenant_id is None:
        stmt = stmt.where(col(TabularOntologyMapping.tenant_id).is_(None))
        stmt = stmt.where(col(DataTable.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(TabularOntologyMapping.tenant_id) == project.tenant_id)
        stmt = stmt.where(col(DataTable.tenant_id) == project.tenant_id)
    return stmt


def is_deactivated_unreadable_mapping(mapping: TabularOntologyMapping) -> bool:
    source_health = (mapping.mapping_config or {}).get(SOURCE_HEALTH_METADATA_KEY)
    return (
        isinstance(source_health, dict)
        and source_health.get("status") == "unreadable"
        and source_health.get("action") == "deactivated_unreadable_source"
    )


__all__ = ["is_deactivated_unreadable_mapping", "source_repair_mapping_rows"]
