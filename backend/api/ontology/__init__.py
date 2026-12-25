"""
Ontology management endpoints: entities, schema, trigger extraction.
"""

import logging
import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlmodel import select

from backend.api.auth import get_current_user
from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import get_session, parse_actor, verify_project_access
from backend.api.ontology.dependencies import router as dependencies_router
from backend.api.ontology.entities import router as entities_router
from backend.api.ontology.entity_batch import router as entity_batch_router
from backend.api.ontology.entity_deletes import router as entity_deletes_router
from backend.api.ontology.entity_document_evidence import router as entity_document_evidence_router
from backend.api.ontology.entity_lifecycle import router as entity_lifecycle_router
from backend.api.ontology.entity_list import router as entity_list_router
from backend.api.ontology.entity_profile_bulk_writes import (
    router as entity_profile_bulk_writes_router,
)
from backend.api.ontology.entity_profile_writes import router as entity_profile_writes_router
from backend.api.ontology.entity_property_changes import router as entity_property_changes_router
from backend.api.ontology.entity_provenance import router as entity_provenance_router
from backend.api.ontology.entity_query import router as entity_query_router
from backend.api.ontology.entity_relationships import router as entity_relationships_router
from backend.api.ontology.entity_relationships_batch import (
    router as entity_relationships_batch_router,
)
from backend.api.ontology.entity_sources import router as entity_sources_router
from backend.api.ontology.entity_timeline import router as entity_timeline_router
from backend.api.ontology.entity_timeseries import router as entity_timeseries_router
from backend.api.ontology.entity_timeseries_deletes import (
    router as entity_timeseries_deletes_router,
)
from backend.api.ontology.entity_timeseries_writes import (
    router as entity_timeseries_writes_router,
)
from backend.api.ontology.functions import router as functions_router
from backend.api.ontology.identifier_resolve import router as identifier_resolve_router
from backend.api.ontology.manual_writes import router as manual_writes_router
from backend.api.ontology.operation_type_deletes import router as operation_type_deletes_router
from backend.api.ontology.operation_verification import router as operation_verification_router
from backend.api.ontology.operations import router as operations_router
from backend.api.ontology.operations_runtime import router as operations_runtime_router
from backend.api.ontology.proposals import router as proposals_router
from backend.api.ontology.relationship_deletes import router as relationship_deletes_router
from backend.api.ontology.relationship_interval_writes import (
    router as relationship_interval_writes_router,
)
from backend.api.ontology.relationship_traverse import router as relationship_traverse_router
from backend.api.ontology.relationship_writes import router as relationship_writes_router
from backend.api.ontology.rules import router as operational_rules_router
from backend.api.ontology.type_catalog import router as type_catalog_router
from backend.api.ontology.value_breakdown import router as value_breakdown_router
from backend.api.ontology.value_history import router as value_history_router
from backend.core.auth.base import AuthUser
from backend.models.knowledge.entities import (
    DEFAULT_ENTITY_TYPES,
    DEFAULT_RELATIONSHIP_TYPES,
    OntologySchema,
)
from backend.modules.project_branches.copy_on_write import ensure_working_copy

router = APIRouter(prefix="/ontology", tags=["ontology"])
router.include_router(proposals_router)
router.include_router(manual_writes_router)
router.include_router(relationship_writes_router)
router.include_router(relationship_interval_writes_router)
router.include_router(relationship_deletes_router)
router.include_router(relationship_traverse_router)
# Literal ``/entities/...`` paths must register before ``/entities/{entity_id}``.
router.include_router(dependencies_router)
router.include_router(entity_query_router)
router.include_router(entity_batch_router)
router.include_router(entity_relationships_batch_router)
router.include_router(value_breakdown_router)
router.include_router(value_history_router)
router.include_router(identifier_resolve_router)
router.include_router(type_catalog_router)
router.include_router(entities_router)
router.include_router(entity_profile_bulk_writes_router)
router.include_router(entity_profile_writes_router)
router.include_router(entity_property_changes_router)
router.include_router(entity_document_evidence_router)
router.include_router(entity_deletes_router)
router.include_router(entity_list_router)
router.include_router(entity_provenance_router)
router.include_router(entity_lifecycle_router)
router.include_router(entity_relationships_router)
router.include_router(entity_sources_router)
router.include_router(entity_timeline_router)
router.include_router(entity_timeseries_router)
router.include_router(entity_timeseries_writes_router)
router.include_router(entity_timeseries_deletes_router)
router.include_router(functions_router)
router.include_router(operations_router)
router.include_router(operation_type_deletes_router)
router.include_router(operation_verification_router)
router.include_router(operations_runtime_router)
router.include_router(operational_rules_router)
logger = logging.getLogger(__name__)


@router.get("/schema")
def get_schema(
    project_id: uuid.UUID = Query(...),
    user: AuthUser = Depends(get_current_user),
) -> dict:
    """Get the project's ontology schema."""
    with get_session() as session:
        verify_project_access(session, project_id, user, capability="ontology.schema.read")
        schema = session.exec(
            select(OntologySchema).where(OntologySchema.project_id == project_id)
        ).first()
        if schema:
            return {
                "entity_types": schema.entity_types,
                "relationship_types": schema.relationship_types,
            }
        return {
            "entity_types": DEFAULT_ENTITY_TYPES,
            "relationship_types": DEFAULT_RELATIONSHIP_TYPES,
        }


class EntityTypeSpec(BaseModel):
    name: str = Field(max_length=64)
    properties: list[str] = Field(default_factory=list)


class RelationshipTypeSpec(BaseModel):
    name: str = Field(max_length=64)
    from_type: str = Field(default="*", max_length=64)
    to_type: str = Field(default="*", max_length=64)


class SchemaUpdate(BaseModel):
    entity_types: list[EntityTypeSpec] | None = None
    relationship_types: list[RelationshipTypeSpec] | None = None


@router.put("/schema")
def update_schema(
    body: SchemaUpdate,
    project_id: uuid.UUID = Query(...),
    user: AuthUser = Depends(get_current_user),
) -> dict:
    """Update the project's ontology schema."""
    with get_session() as session:
        verify_project_access(session, project_id, user, capability="ontology.schema.write")
        schema = session.exec(
            select(OntologySchema).where(OntologySchema.project_id == project_id)
        ).first()
        if schema is None:
            schema = OntologySchema(project_id=project_id)
        else:
            schema = ensure_working_copy(
                session, schema, resource_kind="ontology_schema", display_name="Ontology schema"
            )
        if body.entity_types is not None:
            schema.entity_types = [et.model_dump() for et in body.entity_types]
        if body.relationship_types is not None:
            schema.relationship_types = [rt.model_dump() for rt in body.relationship_types]
        session.add(schema)
        session.commit()
        return {"status": "updated"}


@router.post("/extract", status_code=status.HTTP_202_ACCEPTED)
def trigger_extraction(
    project_id: uuid.UUID = Query(...),
    document_id: Optional[uuid.UUID] = Query(default=None),
    user: AuthUser = Depends(require_tenant_capability("tenant.ontology.manage")),
) -> dict:
    """Trigger entity extraction for a document or entire project.

    This endpoint publishes ``document.chunks.materialized`` for
    already-processed documents; the sensor dispatcher picks those
    events up and dispatches chunk downstream @assets per document.

    Latency is 0–2 minutes vs the legacy actor's immediate
    dispatch — acceptable for an admin-facing pipeline; the agent
    run itself takes longer anyway. Per-document progress is
    tracked in the ``asset_materializations`` stream
    (admin → asset registry page) rather than the legacy
    ``ingestion_jobs`` row.
    """
    from sqlmodel import col, select

    from backend.core.ops.audit_log import record_event
    from backend.models.documents.documents import Document
    from backend.models.projects.projects import get_project_tenant_id
    from backend.modules.asset_graph.assets.document_chunks import (
        DOCUMENTS_PARTITION_SPEC,
    )
    from backend.modules.asset_graph.core.dynamic_partitions import add_partition_key
    from backend.modules.assets.types import AssetKind
    from backend.modules.events import build_domain_event, publish_and_persist
    from backend.modules.lineage.materialization_contract import (
        build_materialization_event_payload,
    )

    # Hard cap on the project-wide fan-out. A project with tens of
    # thousands of complete documents would otherwise issue that
    # many DB writes synchronously in this request handler + queue
    # that many @asset dispatches at the next sensor tick (each
    # one a non-trivial LLM round-trip via the resolution agent).
    # Cap matches the sensor dispatcher's per-tick event_limit
    # default so a single fan-out fits in one dispatch window;
    # admins re-fire the endpoint for the remainder.
    PROJECT_WIDE_CAP = 1000

    with get_session() as session:
        verify_project_access(session, project_id, user, capability="ontology.build.read")

        truncated = False
        if document_id:
            doc = session.get(Document, document_id)
            if doc is None or doc.project_id != project_id:
                raise HTTPException(status_code=404, detail="Document not found")
            doc_ids = [document_id]
            total_complete = 1
        else:
            # Project-wide: announce up to the cap. Re-fire the
            # endpoint for the remainder if truncated.
            count_stmt = (
                select(Document.id)
                .where(col(Document.project_id) == project_id)
                .where(col(Document.processing_status) == "complete")
            )
            total_complete = len(list(session.execute(count_stmt).all()))
            stmt = count_stmt.limit(PROJECT_WIDE_CAP)
            doc_ids = [row[0] for row in session.execute(stmt).all()]
            truncated = total_complete > len(doc_ids)

        actor_id = parse_actor(user)
        tenant_id = get_project_tenant_id(session, project_id)
        announced = 0
        failed = 0
        for doc_id in doc_ids:
            # SAVEPOINT per iteration so a DB error on one doc
            # rolls back ONLY that doc's writes. Without it the
            # outer session.commit() at the end would raise
            # InvalidRequestError after the first DB-level
            # exception and silently lose every successfully-
            # staged sibling.
            try:
                with session.begin_nested():
                    add_partition_key(session, DOCUMENTS_PARTITION_SPEC, str(doc_id))
                    publish_and_persist(
                        session,
                        build_domain_event(
                            actor_id=actor_id,
                            verb="document.chunks.materialized",
                            asset_kind="document",
                            asset_id=doc_id,
                            project_id=project_id,
                            tenant_id=tenant_id,
                            payload=build_materialization_event_payload(
                                base={"source": "admin_trigger"},
                                producer_kind="admin",
                                producer_id=actor_id,
                                materialization_role="document_chunks",
                                target_asset_kind=AssetKind.DOCUMENT,
                                target_asset_id=doc_id,
                                target_mode="commit_existing",
                            ),
                        ),
                    )
                announced += 1
            except Exception:
                logger.exception("Failed to announce doc %s for entity extraction", doc_id)
                failed += 1

        # Audit trail — every other admin mutation surface in the
        # codebase records to audit_log; this one MUST too. Records
        # before commit so the audit row + the announce events
        # commit atomically. ``outcome`` reflects partial-failure
        # when any doc failed.
        record_event(
            session=session,
            event_type="ontology.extraction.triggered",
            actor=user,
            outcome=("success" if failed == 0 else "partial_failure"),
            target_type="project",
            target_id=str(project_id),
            details={
                "document_id": str(document_id) if document_id else None,
                "announced_documents": announced,
                "failed_documents": failed,
                "total_eligible": total_complete,
                "truncated": truncated,
            },
        )
        session.commit()

    return {
        "status": "accepted",
        "announced_documents": announced,
        "failed_documents": failed,
        "total_eligible": total_complete,
        "truncated": truncated,
        "dispatch_via": "sensor",
        "note": (
            "Entities @asset will be dispatched by the sensor "
            "scheduler (~2 minute latency). Track progress in the "
            "admin asset registry page."
            + (
                f" Truncated to {PROJECT_WIDE_CAP} of "
                f"{total_complete} eligible docs — re-fire the "
                "endpoint to announce the rest."
                if truncated
                else ""
            )
        ),
    }
