"""Connector-sync downstream ontology payload helpers."""

from __future__ import annotations

from typing import Any, Optional

from sqlalchemy import or_
from sqlmodel import Session, col, select

from backend.config import settings
from backend.core.jobs.cancel_flag import is_cancel_requested
from backend.models.connectors.ingestion_jobs import IngestionJob, IngestionJobRead

ONTOLOGY_DOWNSTREAM_ASSETS = {
    "document.vectors": "Vector index",
    "entities": "Ontology entities",
}


def _ontology_downstream_payload(session: Session, job: IngestionJob) -> Optional[dict[str, Any]]:
    if job.job_type != "connector_sync":
        return None

    from backend.core.llm.dispatch import has_active_agent
    from backend.models.assets.graph_executions import AssetGraphExecution
    from backend.models.events.domain_events import DomainEvent

    event_stmt = (
        select(DomainEvent)
        .where(col(DomainEvent.project_id) == job.project_id)
        .where(col(DomainEvent.verb) == "document.chunks.materialized")
        .where(DomainEvent.payload["ingestion_job_id"].as_string() == str(job.id))
        .order_by(col(DomainEvent.emitted_at).asc(), col(DomainEvent.id).asc())
    )
    events = list(session.scalars(event_stmt).all())
    document_ids = sorted({event.asset_id for event in events if event.asset_id is not None})
    partition_keys = [str(document_id) for document_id in document_ids]
    tenant_ids = {event.tenant_id for event in events}
    non_null_tenant_ids = [tenant_id for tenant_id in tenant_ids if tenant_id is not None]
    include_legacy_tenant = None in tenant_ids

    rows = []
    if partition_keys:
        execution_stmt = (
            select(AssetGraphExecution)
            .where(col(AssetGraphExecution.partition_key).in_(partition_keys))
            .where(col(AssetGraphExecution.asset_key).in_(list(ONTOLOGY_DOWNSTREAM_ASSETS)))
            .order_by(col(AssetGraphExecution.updated_at).desc())
        )
        if non_null_tenant_ids and include_legacy_tenant:
            execution_stmt = execution_stmt.where(
                or_(
                    col(AssetGraphExecution.tenant_id).is_(None),
                    col(AssetGraphExecution.tenant_id).in_(non_null_tenant_ids),
                )
            )
        elif non_null_tenant_ids:
            execution_stmt = execution_stmt.where(
                col(AssetGraphExecution.tenant_id).in_(non_null_tenant_ids)
            )
        else:
            execution_stmt = execution_stmt.where(col(AssetGraphExecution.tenant_id).is_(None))
        rows = list(session.scalars(execution_stmt).all())

    assets: list[dict[str, Any]] = []
    for asset_key, label in ONTOLOGY_DOWNSTREAM_ASSETS.items():
        scoped = [row for row in rows if row.asset_key == asset_key]
        status_counts = {
            "queued": 0,
            "running": 0,
            "succeeded": 0,
            "dead_letter": 0,
        }
        for row in scoped:
            if row.status in status_counts:
                status_counts[row.status] += 1
        latest = scoped[0] if scoped else None
        assets.append(
            {
                "asset_key": asset_key,
                "label": label,
                "total": len(scoped),
                **status_counts,
                "last_error": latest.last_error if latest is not None else None,
                "last_updated_at": latest.updated_at.isoformat() if latest is not None else None,
            }
        )

    active_agent = has_active_agent(session)
    last_event = events[-1] if events else None
    return {
        "documents_announced": len(document_ids),
        "last_announced_at": last_event.emitted_at.isoformat() if last_event else None,
        "entity_extraction": {
            "auto_extract_entities": settings.auto_extract_entities,
            "active_agent": active_agent,
            "will_dispatch": settings.auto_extract_entities and active_agent,
        },
        "assets": assets,
    }


def snapshot_payload(job: IngestionJob, session: Session | None = None) -> dict:
    import json

    payload = json.loads(IngestionJobRead.model_validate(job).model_dump_json())
    payload["cancel_requested"] = is_cancel_requested(job.id)
    if session is not None:
        downstream = _ontology_downstream_payload(session, job)
        if downstream is not None:
            payload["downstream_ontology"] = downstream
    return payload
