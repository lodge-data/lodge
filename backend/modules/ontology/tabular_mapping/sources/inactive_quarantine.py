"""Quarantine active graph outputs left behind by inactive tabular mappings."""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session, col, select

from backend.core.network.projections import invalidate_network_graph_projection_cache
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.tabular_mapping.sources.quarantine import (
    quarantine_unreadable_mapping_outputs,
)


def quarantine_inactive_mapping_outputs(
    session: Session,
    *,
    project: Project,
    actor_id: uuid.UUID | None,
    max_details: int,
) -> dict[str, Any]:
    rows = _inactive_mapping_rows(session, project=project)
    totals = _empty_quarantine_counts()
    details: list[dict[str, Any]] = []
    quarantined_mappings = 0
    for mapping, datatable in rows:
        quarantine = quarantine_unreadable_mapping_outputs(
            session,
            project=project,
            mapping=mapping,
            datatable=datatable,
            actor_id=actor_id,
        )
        if not any(quarantine.values()):
            continue
        quarantined_mappings += 1
        for key in totals:
            totals[key] += int(quarantine.get(key) or 0)
        if len(details) < max_details:
            details.append(
                {
                    "mapping_id": str(mapping.id),
                    "datatable_id": str(datatable.id),
                    "mapping_name": mapping.name,
                    "datatable_name": datatable.display_name,
                    "entity_type": str((mapping.mapping_config or {}).get("entity_type") or ""),
                    "mapping_status": mapping.status,
                    "quarantine": quarantine,
                }
            )
    session.flush()
    if any(totals.values()):
        invalidate_network_graph_projection_cache(
            session,
            project_id=project.id,
            tenant_id=project.tenant_id,
        )
    return {
        "inactive_mappings_scanned": len(rows),
        "quarantined_mappings": quarantined_mappings,
        "quarantined_details": details,
        "quarantined_details_truncated": max(quarantined_mappings - len(details), 0),
        "quarantine": totals,
    }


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
        .order_by(col(TabularOntologyMapping.updated_at).desc(), col(TabularOntologyMapping.id))
    )
    if project.tenant_id is None:
        stmt = stmt.where(col(TabularOntologyMapping.tenant_id).is_(None))
        stmt = stmt.where(col(DataTable.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(TabularOntologyMapping.tenant_id) == project.tenant_id)
        stmt = stmt.where(col(DataTable.tenant_id) == project.tenant_id)
    return list(session.exec(stmt).all())


def _empty_quarantine_counts() -> dict[str, int]:
    return {
        "archived_entities": 0,
        "deleted_relationship_edges": 0,
        "deleted_relationship_contributions": 0,
        "revoked_identifier_claims": 0,
        "deleted_time_series_refs": 0,
    }


__all__ = ["quarantine_inactive_mapping_outputs"]
