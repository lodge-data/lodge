"""Durable source-unit associations for resolved ontology entities."""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterable, Mapping
from typing import Any

from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ontology.branch_visibility import owned_by_clause
from backend.models.assets.edges import AssetEdge, EmitterEnvelope
from backend.models.connectors.ingestion_jobs import IngestionJob
from backend.models.knowledge.entities import Entity
from backend.modules.asset_locators import validate_asset_locator
from backend.modules.assets import AssetKind
from backend.modules.lineage import record_edge

ENTITY_SOURCE_EDGE_TYPE = "describes"
ENTITY_SOURCE_KINDS = frozenset({AssetKind.DOCUMENT, AssetKind.DATATABLE})
MAX_SOURCE_ASSIGNMENTS = 1_000
MAX_SOURCE_CONTEXT_BYTES = 16_384


class EntitySourceLinkError(ValueError):
    """Raised when a source assignment violates scope or locator contracts."""


def attach_entity_sources(
    session: Session,
    *,
    project_id: uuid.UUID,
    assignments: Iterable[Mapping[str, Any]],
    tenant_id: uuid.UUID | None,
    emitter: EmitterEnvelope,
) -> list[AssetEdge]:
    """Attach validated source units to resolved entities idempotently."""

    items = list(assignments)
    if not items:
        raise EntitySourceLinkError("assignments must not be empty")
    if len(items) > MAX_SOURCE_ASSIGNMENTS:
        raise EntitySourceLinkError(
            f"assignments contains {len(items)} items; maximum is {MAX_SOURCE_ASSIGNMENTS}"
        )

    links: list[AssetEdge] = []
    for index, assignment in enumerate(items):
        try:
            entity_id = uuid.UUID(str(assignment.get("entity_id") or ""))
            source_id = uuid.UUID(str(assignment.get("source_asset_id") or ""))
            source_kind = AssetKind(str(assignment.get("source_asset_kind") or ""))
        except (TypeError, ValueError) as exc:
            raise EntitySourceLinkError(
                f"assignments[{index}] has invalid ids or asset kind"
            ) from exc
        if source_kind not in ENTITY_SOURCE_KINDS:
            raise EntitySourceLinkError(
                f"assignments[{index}].source_asset_kind must be document or datatable"
            )
        entity = session.get(Entity, entity_id)
        if entity is None or entity.project_id != project_id or entity.archived_at is not None:
            raise EntitySourceLinkError(
                f"assignments[{index}].entity_id is not an active project entity"
            )
        if entity.tenant_id != tenant_id:
            raise EntitySourceLinkError(
                f"assignments[{index}].entity_id is outside the tenant scope"
            )
        from backend.modules.ontology.operations.object_state import ensure_branch_entity

        entity = ensure_branch_entity(session, entity)

        raw_locator = assignment.get("source_locator")
        locator = validate_asset_locator(
            source_kind,
            raw_locator if isinstance(raw_locator, Mapping) else raw_locator,
            role=f"assignments[{index}].source_locator",
        )
        _validate_extractable_source(source_kind, locator)
        context = assignment.get("context")
        if context is not None and not isinstance(context, Mapping):
            raise EntitySourceLinkError(f"assignments[{index}].context must be an object")
        try:
            context_bytes = len(
                json.dumps(dict(context or {}), ensure_ascii=False, separators=(",", ":")).encode()
            )
        except (TypeError, ValueError) as exc:
            raise EntitySourceLinkError(
                f"assignments[{index}].context must contain JSON values"
            ) from exc
        if context_bytes > MAX_SOURCE_CONTEXT_BYTES:
            raise EntitySourceLinkError(
                f"assignments[{index}].context exceeds {MAX_SOURCE_CONTEXT_BYTES} bytes"
            )
        links.append(
            record_edge(
                session,
                upstream_kind=source_kind,
                upstream_id=source_id,
                downstream_kind=AssetKind.ENTITY,
                downstream_id=entity.id,
                edge_type=ENTITY_SOURCE_EDGE_TYPE,
                tenant_id=tenant_id,
                locator=locator,
                downstream_locator=None,
                edge_metadata={"context": dict(context or {})},
                emitter=emitter,
            )
        )
    return links


def entity_source_links(
    session: Session,
    *,
    project_id: uuid.UUID,
    entity_ids: Iterable[uuid.UUID] | None = None,
    link_ids: Iterable[uuid.UUID] | None = None,
) -> list[AssetEdge]:
    """List source links in the exact active branch and project scope."""

    stmt = (
        select(AssetEdge)
        .join(Entity, col(Entity.id) == col(AssetEdge.downstream_id))
        .where(
            col(Entity.project_id) == project_id,
            col(AssetEdge.downstream_kind) == AssetKind.ENTITY.value,
            col(AssetEdge.edge_type) == ENTITY_SOURCE_EDGE_TYPE,
        )
    )
    branch_id = current_project_branch_id()
    stmt = stmt.where(owned_by_clause(AssetEdge, branch_id))
    entity_id_list = list(entity_ids or ())
    if entity_id_list:
        stmt = stmt.where(col(AssetEdge.downstream_id).in_(entity_id_list))
    link_id_list = list(link_ids or ())
    if link_id_list:
        stmt = stmt.where(col(AssetEdge.id).in_(link_id_list))
    return list(
        session.scalars(
            stmt.order_by(col(AssetEdge.created_at).asc(), col(AssetEdge.id).asc())
        ).all()
    )


def source_link_payload(link: AssetEdge) -> dict[str, Any]:
    metadata = link.edge_metadata or {}
    return {
        "source_link_id": str(link.id),
        "entity_id": str(link.downstream_id),
        "source_asset_kind": link.upstream_kind,
        "source_asset_id": str(link.upstream_id),
        "source_locator": link.locator,
        "context": metadata.get("context") if isinstance(metadata, dict) else {},
        "created_at": link.created_at.isoformat(),
    }


def create_source_extraction_job(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    started_by: uuid.UUID,
    links: Iterable[AssetEdge],
) -> tuple[IngestionJob, bool]:
    """Get or persist one cancellable extraction job for an exact link set."""

    rows = list(links)
    if not rows:
        raise EntitySourceLinkError("source_link_ids must not be empty")
    for link in rows:
        _validate_extractable_link(link)
    branch_id = current_project_branch_id()
    link_ids = sorted(str(link.id) for link in rows)
    request_key = ":".join([str(project_id), str(branch_id or "main"), *link_ids])
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:lock_key, 0))"),
        {"lock_key": f"entity-source-extraction:{request_key}"},
    )
    open_jobs = session.scalars(
        select(IngestionJob).where(
            col(IngestionJob.project_id) == project_id,
            col(IngestionJob.job_type) == "entity_source_fact_extraction",
            col(IngestionJob.status).in_(["pending", "running"]),
        )
    ).all()
    for existing in open_jobs:
        if (existing.result_details or {}).get("request_key") == request_key:
            return existing, False
    job = IngestionJob(
        project_id=project_id,
        project_branch_id=branch_id,
        tenant_id=tenant_id,
        started_by=started_by,
        status="pending",
        job_type="entity_source_fact_extraction",
        total_files=len(rows),
        result_details={
            "phase": "queued",
            "phase_label": "Queued for fact extraction",
            "source_link_ids": link_ids,
            "request_key": request_key,
        },
    )
    session.add(job)
    session.flush()
    return job, True


def _validate_extractable_link(link: AssetEdge) -> None:
    _validate_extractable_source(AssetKind(link.upstream_kind), link.locator)


def _validate_extractable_source(source_kind: AssetKind, locator: Mapping[str, Any] | None) -> None:
    raw_locator = locator or {}
    if source_kind == AssetKind.DOCUMENT:
        supported = {"chunk_id", "chunk_index", "page_number", "start_offset", "end_offset"}
        unsupported = set(raw_locator) - supported
        if unsupported:
            raise EntitySourceLinkError(
                "document fact extraction cannot resolve locator fields: "
                + ", ".join(sorted(unsupported))
            )
        return
    if source_kind == AssetKind.DATATABLE:
        if not any(key in raw_locator for key in ("row_key", "row_ids", "row_range", "identity")):
            raise EntitySourceLinkError(
                "datatable fact extraction requires a row_key, row_ids, row_range, "
                "or identity locator"
            )
        return
    raise EntitySourceLinkError(f"fact extraction does not support {source_kind.value}")


__all__ = [
    "ENTITY_SOURCE_EDGE_TYPE",
    "ENTITY_SOURCE_KINDS",
    "EntitySourceLinkError",
    "attach_entity_sources",
    "create_source_extraction_job",
    "entity_source_links",
    "source_link_payload",
]
