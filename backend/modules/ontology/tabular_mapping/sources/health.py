"""Health checks for DataTable sources behind active ontology mappings."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from sqlmodel import Session, col, select

from backend.core.middleware.tenant_context import set_current_tenant_id
from backend.core.network.projections import invalidate_network_graph_projection_cache
from backend.models.knowledge.identity_resolution import EntityGraphRevision
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import STORAGE_FORMAT_ICEBERG, DataTable
from backend.models.tables.files import CONTENT_DATA, DataTableFile
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.models.tables.transactions import DataTableTransaction
from backend.modules.assets.types import AssetKind
from backend.modules.events.bus import build_domain_event, publish_and_persist
from backend.modules.object_storage.base import ObjectStorageBackend, ObjectStorageError
from backend.modules.object_storage.factory import get_object_storage
from backend.modules.ontology.identity_resolution.revisions.revisions import (
    active_entity_graph_revision_id,
    refresh_entity_graph_revision_metadata,
)
from backend.modules.ontology.projection.materialization_run_cancellation import (
    cancel_queued_runs_of_inactive_mapping,
)
from backend.modules.ontology.tabular_mapping.sources.health_constants import (
    SOURCE_HEALTH_METADATA_KEY,
)
from backend.modules.ontology.tabular_mapping.sources.inactive_quarantine import (
    quarantine_inactive_mapping_outputs,
)
from backend.modules.ontology.tabular_mapping.sources.quarantine import (
    inactive_mapping_output_health,
    quarantine_unreadable_mapping_outputs,
)

MAX_SOURCE_HEALTH_DETAILS = 100


def project_active_mapping_source_health(
    session: Session,
    *,
    project: Project,
    max_details: int = MAX_SOURCE_HEALTH_DETAILS,
) -> dict[str, Any]:
    """Summarize source storage health for active tabular ontology mappings."""

    set_current_tenant_id(project.tenant_id)
    backend = get_object_storage()
    rows = _active_mapping_rows(session, project=project)
    details: list[dict[str, Any]] = []
    status_counts = {"readable": 0, "degraded": 0, "unreadable": 0, "unknown": 0}
    for mapping, datatable in rows:
        health = datatable_source_health(session, datatable=datatable, backend=backend)
        status = str(health["status"])
        status_counts[status] = status_counts.get(status, 0) + 1
        if status != "readable":
            if len(details) < max_details:
                details.append(
                    {
                        "mapping_id": str(mapping.id),
                        "datatable_id": str(datatable.id),
                        "mapping_name": mapping.name,
                        "datatable_name": datatable.display_name,
                        "entity_type": str((mapping.mapping_config or {}).get("entity_type") or ""),
                        **health,
                    }
                )
    return {
        "active_mappings_scanned": len(rows),
        "readable_mappings": status_counts.get("readable", 0),
        "degraded_mappings": status_counts.get("degraded", 0),
        "unreadable_mappings": status_counts.get("unreadable", 0),
        "detail_limit": max_details,
        "details_truncated": max(
            status_counts.get("degraded", 0)
            + status_counts.get("unreadable", 0)
            + status_counts.get("unknown", 0)
            - len(details),
            0,
        ),
        "unknown_mappings": status_counts.get("unknown", 0),
        "details": details,
    }


def deactivate_unreadable_active_mappings(
    session: Session,
    *,
    project: Project,
    actor_id: uuid.UUID | None,
    max_details: int = MAX_SOURCE_HEALTH_DETAILS,
) -> dict[str, Any]:
    """Move active mappings with unrecoverable source storage out of the hot path."""

    set_current_tenant_id(project.tenant_id)
    backend = get_object_storage()
    rows = _active_mapping_rows(session, project=project)
    deactivated: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    total_quarantined = {
        "archived_entities": 0,
        "deleted_relationship_edges": 0,
        "deleted_relationship_contributions": 0,
        "revoked_identifier_claims": 0,
        "deleted_time_series_refs": 0,
    }
    for mapping, datatable in rows:
        health = datatable_source_health(session, datatable=datatable, backend=backend)
        if health["status"] != "unreadable":
            if health["status"] == "degraded" and len(skipped) < max_details:
                skipped.append(
                    {
                        "mapping_id": str(mapping.id),
                        "datatable_id": str(datatable.id),
                        "status": health["status"],
                        "reason": health["reason"],
                    }
                )
            continue
        quarantine = quarantine_unreadable_mapping_outputs(
            session,
            project=project,
            mapping=mapping,
            datatable=datatable,
            actor_id=actor_id,
        )
        for key in total_quarantined:
            total_quarantined[key] += int(quarantine.get(key) or 0)
        mapping.status = "superseded"
        config = dict(mapping.mapping_config or {})
        config[SOURCE_HEALTH_METADATA_KEY] = {
            "status": "unreadable",
            "action": "deactivated_unreadable_source",
            "reason": health["reason"],
            "checked_at": datetime.now(timezone.utc).isoformat(),
            "source_tier": health.get("source_tier"),
            "issues": health.get("issues") or [],
            "quarantine": quarantine,
        }
        mapping.mapping_config = config
        session.add(mapping)
        cancel_queued_runs_of_inactive_mapping(session, mapping=mapping)
        publish_and_persist(
            session,
            build_domain_event(
                tenant_id=project.tenant_id,
                actor_id=actor_id,
                verb="ontology.tabular.mapping.deactivated_unreadable_source",
                asset_kind=AssetKind.DATATABLE.value,
                asset_id=datatable.id,
                project_id=project.id,
                payload={
                    "mapping_id": str(mapping.id),
                    "datatable_id": str(datatable.id),
                    "reason": health["reason"],
                    "issues": health.get("issues") or [],
                },
            ),
        )
        if len(deactivated) < max_details:
            deactivated.append(
                {
                    "mapping_id": str(mapping.id),
                    "datatable_id": str(datatable.id),
                    "mapping_name": mapping.name,
                    "datatable_name": datatable.display_name,
                    "entity_type": str((mapping.mapping_config or {}).get("entity_type") or ""),
                    "reason": health["reason"],
                    "issues": health.get("issues") or [],
                    "quarantine": quarantine,
                }
            )
    session.flush()
    inactive_quarantine = quarantine_inactive_mapping_outputs(
        session,
        project=project,
        actor_id=actor_id,
        max_details=max_details,
    )
    for key in total_quarantined:
        total_quarantined[key] += int((inactive_quarantine["quarantine"]).get(key) or 0)
    if any(total_quarantined.values()):
        active_revision_id = active_entity_graph_revision_id(session, project_id=project.id)
        if active_revision_id is not None:
            active_revision = session.get(EntityGraphRevision, active_revision_id)
            if active_revision is not None:
                refresh_entity_graph_revision_metadata(session, revision=active_revision)
        invalidate_network_graph_projection_cache(
            session,
            project_id=project.id,
            tenant_id=project.tenant_id,
        )
    return {
        "active_mappings_scanned": len(rows),
        "deactivated_mappings": sum(1 for mapping, _ in rows if mapping.status == "superseded"),
        "deactivated_details": deactivated,
        "deactivated_details_truncated": max(
            sum(1 for mapping, _ in rows if mapping.status == "superseded") - len(deactivated),
            0,
        ),
        "degraded_skipped": skipped,
        "inactive_mapping_outputs": inactive_quarantine,
        "quarantine": total_quarantined,
    }


def datatable_source_health(
    session: Session,
    *,
    datatable: DataTable,
    backend: ObjectStorageBackend | None = None,
) -> dict[str, Any]:
    """Check whether a DataTable can serve rows without hydrating its blobs."""

    storage = backend or get_object_storage()
    primary_issues = _transaction_storage_issues(session, datatable=datatable, backend=storage)
    if not primary_issues and datatable.live_transaction_id is not None:
        return {
            "status": "readable",
            "source_tier": "transaction",
            "reason": None,
            "issues": [],
        }

    fallback_tier = _fallback_readable_tier(session, datatable=datatable, backend=storage)
    if fallback_tier is not None:
        return {
            "status": "degraded" if primary_issues else "readable",
            "source_tier": fallback_tier,
            "reason": "primary transaction storage is unavailable; fallback tier is readable"
            if primary_issues
            else None,
            "issues": primary_issues,
        }
    issues = primary_issues or ["no live transaction, live table, or archive is readable"]
    if _has_unknown_storage_issue(issues):
        return {
            "status": "unknown",
            "source_tier": None,
            "reason": "; ".join(issues[:3]),
            "issues": issues,
        }
    return {
        "status": "unreadable",
        "source_tier": None,
        "reason": "; ".join(issues[:3]),
        "issues": issues,
    }


def _transaction_storage_issues(
    session: Session,
    *,
    datatable: DataTable,
    backend: ObjectStorageBackend,
) -> list[str]:
    if datatable.live_transaction_id is None:
        return ["datatable has no live_transaction_id"]
    tx = session.get(DataTableTransaction, datatable.live_transaction_id)
    if tx is None:
        return [f"live transaction {datatable.live_transaction_id} is missing"]
    if tx.datatable_id != datatable.id:
        return [f"live transaction {tx.id} belongs to datatable {tx.datatable_id}"]
    if datatable.storage_format == STORAGE_FORMAT_ICEBERG:
        # Iceberg manifests own file tracking; there are no DataTableFile rows.
        # The rows live in the catalog table addressed by the transaction's
        # snapshot, so health is "a live transaction carrying a snapshot id"
        # (the DataTableFile-blob walk below is native-only).
        if tx.iceberg_snapshot_id is None:
            return [f"iceberg transaction {tx.id} has no snapshot id"]
        return []
    active_files = session.scalars(
        select(DataTableFile)
        .where(col(DataTableFile.datatable_id) == datatable.id)
        .where(col(DataTableFile.end_transaction_id).is_(None))
        .order_by(col(DataTableFile.file_order), col(DataTableFile.created_at))
    ).all()
    issues: list[str] = []
    data_files = [file for file in active_files if file.content == CONTENT_DATA]
    if int(datatable.row_count or 0) > 0 and not data_files:
        issues.append("datatable has rows but no active data files")
    for file in active_files:
        key = file.parquet_object_key
        if not key:
            issues.append(f"active file {file.id} has no parquet_object_key")
            continue
        exists = _object_exists(backend, key)
        if exists is False:
            issues.append(f"missing object-storage blob {key}")
        elif exists is None:
            issues.append(f"object-storage existence check failed for {key}")
    return issues


def _fallback_readable_tier(
    session: Session,
    *,
    datatable: DataTable,
    backend: ObjectStorageBackend,
) -> str | None:
    archive_key = datatable.archived_parquet_key
    if archive_key and _object_exists(backend, archive_key):
        return "archive"
    return None


def _object_exists(backend: ObjectStorageBackend, key: str) -> bool | None:
    try:
        return backend.exists(key)
    except ObjectStorageError:
        return None


def _has_unknown_storage_issue(issues: list[str]) -> bool:
    return any("existence check failed" in issue for issue in issues)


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
    if project.tenant_id is None:
        stmt = stmt.where(col(TabularOntologyMapping.tenant_id).is_(None))
        stmt = stmt.where(col(DataTable.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(TabularOntologyMapping.tenant_id) == project.tenant_id)
        stmt = stmt.where(col(DataTable.tenant_id) == project.tenant_id)
    return list(session.exec(stmt).all())


__all__ = [
    "SOURCE_HEALTH_METADATA_KEY",
    "datatable_source_health",
    "deactivate_unreadable_active_mappings",
    "inactive_mapping_output_health",
    "project_active_mapping_source_health",
]
