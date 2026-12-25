"""Repair inactive tabular mappings needed for document source context."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from sqlmodel import Session, col, select

from backend.core.network.projections import invalidate_network_graph_projection_cache
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.assets import AssetKind
from backend.modules.events.bus import build_domain_event, publish_and_persist
from backend.modules.ontology.document_authority.enrichment import (
    document_authority_enrichment_needs_for_project,
)
from backend.modules.ontology.tabular_mapping.sources.health import datatable_source_health

SOURCE_CONTEXT_REPAIR_METADATA_KEY = "document_authority_source_context_repair"


def repair_document_authority_source_context_mappings(
    session: Session,
    *,
    project: Project,
    entity_type_name: str,
    namespaces: list[str],
    actor_id: uuid.UUID | None,
    apply: bool,
    max_groups: int = 1000,
    max_source_rows: int = 100_000,
    max_details: int = 50,
) -> dict[str, Any]:
    """Reactivate inactive mappings proven necessary by source-context audits."""

    enrichment = document_authority_enrichment_needs_for_project(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=entity_type_name,
        namespaces=namespaces,
        max_groups=max_groups,
        max_source_rows=max_source_rows,
    )
    repair_plan = (
        (enrichment.get("source_context_summary") or {}).get("source_context_repair_plan")
        or {}
    )
    target_ids = [
        uuid.UUID(str(mapping_id))
        for mapping_id in repair_plan.get(
            "inactive_mapping_ids_without_active_replacement"
        )
        or []
    ]
    activated: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    eligible_count = 0
    skipped_count = 0
    projection_invalidated = False
    for mapping_id in target_ids:
        mapping = _load_project_mapping(session, project=project, mapping_id=mapping_id)
        if mapping is None:
            skipped_count += 1
            _append_detail(
                skipped,
                max_details=max_details,
                detail={"mapping_id": str(mapping_id), "reason": "mapping_not_found"},
            )
            continue
        datatable = _load_project_datatable(session, project=project, mapping=mapping)
        guard = _reactivation_guard(
            session,
            project=project,
            mapping=mapping,
            datatable=datatable,
        )
        if not guard["ok"]:
            skipped_count += 1
            _append_detail(skipped, max_details=max_details, detail=guard["detail"])
            continue
        eligible_count += 1
        detail = _mapping_detail(mapping, reason="eligible_for_reactivation")
        if apply:
            _reactivate_mapping(
                session,
                project=project,
                mapping=mapping,
                actor_id=actor_id,
                entity_type_name=entity_type_name,
                namespaces=namespaces,
                repair_plan=repair_plan,
            )
            detail["status_after"] = "active"
        _append_detail(activated, max_details=max_details, detail=detail)

    if apply and eligible_count:
        invalidate_network_graph_projection_cache(
            session,
            project_id=project.id,
            tenant_id=project.tenant_id,
        )
        projection_invalidated = True
        session.flush()

    return {
        "options": {
            "apply": apply,
            "entity_type_name": entity_type_name,
            "namespaces": namespaces,
            "max_groups": max_groups,
            "max_source_rows": max_source_rows,
            "max_details": max_details,
        },
        "source_context_repair_plan": repair_plan,
        "target_mapping_count": len(target_ids),
        "eligible_mapping_count": eligible_count,
        "activated_mapping_count": eligible_count if apply else 0,
        "skipped_mapping_count": skipped_count,
        "details": activated,
        "details_truncated": max(eligible_count - len(activated), 0),
        "skipped": skipped,
        "skipped_truncated": max(skipped_count - len(skipped), 0),
        "projection_invalidated": projection_invalidated,
    }


def _load_project_mapping(
    session: Session,
    *,
    project: Project,
    mapping_id: uuid.UUID,
) -> TabularOntologyMapping | None:
    stmt = (
        select(TabularOntologyMapping)
        .where(col(TabularOntologyMapping.id) == mapping_id)
        .where(col(TabularOntologyMapping.project_id) == project.id)
    )
    if project.tenant_id is None:
        stmt = stmt.where(col(TabularOntologyMapping.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(TabularOntologyMapping.tenant_id) == project.tenant_id)
    return session.exec(stmt).first()


def _load_project_datatable(
    session: Session,
    *,
    project: Project,
    mapping: TabularOntologyMapping,
) -> DataTable | None:
    stmt = (
        select(DataTable)
        .where(col(DataTable.id) == mapping.datatable_id)
        .where(col(DataTable.project_id) == project.id)
    )
    if project.tenant_id is None:
        stmt = stmt.where(col(DataTable.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(DataTable.tenant_id) == project.tenant_id)
    return session.exec(stmt).first()


def _reactivation_guard(
    session: Session,
    *,
    project: Project,
    mapping: TabularOntologyMapping,
    datatable: DataTable | None,
) -> dict[str, Any]:
    detail = _mapping_detail(mapping)
    if datatable is None:
        detail["reason"] = "datatable_not_found"
        return {"ok": False, "detail": detail}
    if mapping.status == "active":
        detail["reason"] = "already_active"
        return {"ok": False, "detail": detail}
    entity_type = str((mapping.mapping_config or {}).get("entity_type") or "")
    if not entity_type:
        detail["reason"] = "missing_entity_type"
        return {"ok": False, "detail": detail}
    replacement = _active_same_datatable_entity_mapping(
        session,
        project=project,
        mapping=mapping,
        entity_type=entity_type,
    )
    if replacement is not None:
        detail["reason"] = "active_replacement_exists"
        detail["active_replacement_mapping_id"] = str(replacement.id)
        return {"ok": False, "detail": detail}
    source_health = datatable_source_health(session, datatable=datatable)
    detail["source_health_status"] = source_health.get("status")
    detail["source_health_reason"] = source_health.get("reason")
    detail["source_health_tier"] = source_health.get("source_tier")
    source_health_status = source_health.get("status")
    if source_health_status == "unreadable":
        detail["reason"] = "source_unreadable"
        detail["source_health_issues"] = source_health.get("issues") or []
        return {"ok": False, "detail": detail}
    if source_health_status == "unknown":
        detail["reason"] = "source_health_unknown"
        detail["source_health_issues"] = source_health.get("issues") or []
        return {"ok": False, "detail": detail}
    detail["reason"] = "eligible_for_reactivation"
    return {"ok": True, "detail": detail}


def _active_same_datatable_entity_mapping(
    session: Session,
    *,
    project: Project,
    mapping: TabularOntologyMapping,
    entity_type: str,
) -> TabularOntologyMapping | None:
    stmt = (
        select(TabularOntologyMapping)
        .where(col(TabularOntologyMapping.project_id) == project.id)
        .where(col(TabularOntologyMapping.datatable_id) == mapping.datatable_id)
        .where(col(TabularOntologyMapping.id) != mapping.id)
        .where(col(TabularOntologyMapping.status) == "active")
        .where(TabularOntologyMapping.mapping_config["entity_type"].astext == entity_type)
        .order_by(col(TabularOntologyMapping.updated_at).desc())
    )
    if project.tenant_id is None:
        stmt = stmt.where(col(TabularOntologyMapping.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(TabularOntologyMapping.tenant_id) == project.tenant_id)
    return session.exec(stmt).first()


def _reactivate_mapping(
    session: Session,
    *,
    project: Project,
    mapping: TabularOntologyMapping,
    actor_id: uuid.UUID | None,
    entity_type_name: str,
    namespaces: list[str],
    repair_plan: dict[str, Any],
) -> None:
    now = datetime.now(timezone.utc)
    previous_status = mapping.status
    config = dict(mapping.mapping_config or {})
    previous_repair_metadata = config.get(SOURCE_CONTEXT_REPAIR_METADATA_KEY)
    config[SOURCE_CONTEXT_REPAIR_METADATA_KEY] = {
        "reactivated_at": now.isoformat(),
        "previous_status": previous_status,
        "previous_metadata": previous_repair_metadata,
        "entity_type_name": entity_type_name,
        "namespaces": namespaces,
        "repair_plan_counts": {
            "inactive_rows_without_active_replacement": int(
                repair_plan.get("inactive_rows_without_active_replacement") or 0
            ),
            "groups_with_inactive_rows_without_active_replacement": int(
                repair_plan.get("groups_with_inactive_rows_without_active_replacement")
                or 0
            ),
        },
    }
    mapping.mapping_config = config
    mapping.status = "active"
    mapping.approved_at = now
    mapping.approved_by = actor_id
    session.add(mapping)
    publish_and_persist(
        session,
        build_domain_event(
            tenant_id=project.tenant_id,
            actor_id=actor_id,
            verb="ontology.document_authority.source_context_mapping_reactivated",
            asset_kind=AssetKind.TABULAR_ONTOLOGY_MAPPING.value,
            asset_id=mapping.id,
            project_id=project.id,
            payload={
                "mapping_id": str(mapping.id),
                "datatable_id": str(mapping.datatable_id),
                "previous_status": previous_status,
                "entity_type": str((mapping.mapping_config or {}).get("entity_type") or ""),
                "document_entity_type": entity_type_name,
                "namespaces": namespaces,
            },
        ),
    )


def _mapping_detail(
    mapping: TabularOntologyMapping,
    *,
    reason: str | None = None,
) -> dict[str, Any]:
    detail = {
        "mapping_id": str(mapping.id),
        "datatable_id": str(mapping.datatable_id),
        "mapping_name": mapping.name,
        "mapping_status": mapping.status,
        "entity_type": str((mapping.mapping_config or {}).get("entity_type") or ""),
    }
    if reason is not None:
        detail["reason"] = reason
    return detail


def _append_detail(
    rows: list[dict[str, Any]],
    *,
    max_details: int,
    detail: dict[str, Any],
) -> None:
    if len(rows) < max_details:
        rows.append(detail)


__all__ = [
    "SOURCE_CONTEXT_REPAIR_METADATA_KEY",
    "repair_document_authority_source_context_mappings",
]
