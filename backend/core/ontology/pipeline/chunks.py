"""Ontology extraction pipeline."""

import logging
import uuid

from openai import AsyncOpenAI

from backend.core.ontology.agents.candidates import comparable_types_or_none
from backend.core.ontology.extraction.entities import extract_entities_from_chunk
from backend.core.ontology.extraction.normalization import resolve_extracted_entity_for_write
from backend.core.ontology.provenance.properties import document_chunk_source_locator
from backend.core.ontology.resolution.simple import find_candidates, resolve_entity
from backend.models.projects.projects import get_project_tenant_id
from backend.modules.assets import AssetKind
from backend.modules.lineage import latest_materialization
from backend.modules.ontology.asset_contracts.service import resolve_entity_resolution_contract
from backend.modules.ontology.document_projectors.entity import (
    DOCUMENT_ENTITY_PROJECTOR_KEY,
    document_entity_projector_id,
    document_entity_write_scope,
)
from backend.modules.ontology.entity_profiles.service import materialize_entity_profiles_for_ids
from backend.modules.ontology.project_ontology.extension import effective_ontology_schema
from backend.modules.ontology.projection.contract import (
    ProjectionContractError,
    complete_projection_run,
    mark_projection_stage,
    start_projection_run,
)
from backend.modules.ontology.projection.runner import DEFAULT_PROJECTION_STAGE_ORDER
from backend.modules.ontology.source_entities.contributions import (
    document_entity_contribution_key,
    project_source_entity_contribution,
    upsert_source_entity_contribution,
)

logger = logging.getLogger(__name__)


def _coerce_document_uuid(raw: str | None) -> uuid.UUID | None:
    if not raw:
        return None
    try:
        parsed = uuid.UUID(str(raw))
    except (TypeError, ValueError):
        return None
    if parsed.int == 0:
        return None
    return parsed


async def process_chunk_entities(
    client: AsyncOpenAI,
    model: str,
    session_factory,
    project_id: uuid.UUID,
    chunk_text: str,
    document_id: str = "",
    document_title: str = "",
    chunk_id: uuid.UUID | None = None,
    provider: str = "openai",
) -> dict:
    """Extract and resolve entities from a single chunk.

    Returns {"entities_created": int, "entities_merged": int, "relationships": int}.

    `provider` is passed through to the extract/resolve helpers so they
    can attribute LLM token usage to the right provider when metering.
    """
    with session_factory() as session:
        schema = effective_ontology_schema(session, project_id=project_id)
        project_tenant_id = get_project_tenant_id(session, project_id)

    extraction = await extract_entities_from_chunk(
        client=client,
        model=model,
        chunk_text=chunk_text,
        schema=schema,
        document_title=document_title,
        provider=provider,
    )

    raw_entities = extraction.get("entities", [])
    if not raw_entities:
        return {"entities_created": 0, "entities_merged": 0, "relationships": 0}

    created = 0
    merged = 0
    reused = 0
    entity_ids: set[uuid.UUID] = set()

    doc_uuid = _coerce_document_uuid(document_id)
    if doc_uuid is None:
        raise ProjectionContractError(
            "document ontology projection requires a valid source document_id"
        )
    with session_factory() as session:
        source_materialization = latest_materialization(
            session,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=doc_uuid,
            tenant_id=project_tenant_id,
        )
        projection_run, projection_envelope = start_projection_run(
            session,
            tenant_id=project_tenant_id,
            project_id=project_id,
            source_asset_kind=AssetKind.DOCUMENT,
            source_asset_id=doc_uuid,
            source_materialization_id=(
                source_materialization.id if source_materialization else None
            ),
            source_locator=document_chunk_source_locator(chunk_id=chunk_id),
            trigger_kind="document_extraction",
            projector_id=document_entity_projector_id(doc_uuid),
            write_scope=document_entity_write_scope(doc_uuid),
            metadata={
                "entity_projector_key": DOCUMENT_ENTITY_PROJECTOR_KEY,
                "document_title": document_title,
                "chunk_id": str(chunk_id) if chunk_id else None,
                "provider": provider,
                "projection_stage_order": list(DEFAULT_PROJECTION_STAGE_ORDER),
            },
            stage_statuses={
                "entity_projection": {"status": "running"},
                "entity_resolution": {"status": "skipped"},
                "profile_consolidation": {"status": "pending"},
                "deterministic_relationship_projection": {"status": "skipped"},
                "inferred_relationship_projection": {"status": "skipped"},
                "review_decisions": {"status": "skipped"},
                "graph_writes": {"status": "pending"},
                "stale_cleanup": {"status": "pending"},
            },
        )
        for raw in raw_entities:
            canonical = resolve_extracted_entity_for_write(
                session,
                tenant_id=project_tenant_id,
                project_id=project_id,
                raw_entity=raw,
                source_asset_kind=AssetKind.DOCUMENT,
                source_asset_id=doc_uuid,
                source_locator=document_chunk_source_locator(chunk_id=chunk_id),
                source_materialization_id=(
                    source_materialization.id if source_materialization else None
                ),
                projection_run_id=projection_run.id,
                extractor={"kind": "document_chunk_entities", "provider": provider},
            )
            if canonical is None:
                continue
            name = canonical.name
            etype = canonical.entity_type
            props = canonical.properties
            context = canonical.context
            raw_for_resolution = canonical.as_raw_entity()

            candidates = await find_candidates(
                session,
                project_id,
                name,
                etype,
                comparable_types=comparable_types_or_none(
                    session,
                    tenant_id=project_tenant_id,
                    project_id=project_id,
                    entity_type=etype,
                ),
            )

            match = await resolve_entity(
                client=client,
                model=model,
                extracted=raw_for_resolution,
                candidates=candidates,
                chunk_context=chunk_text,
                provider=provider,
            )

            contribution = upsert_source_entity_contribution(
                session,
                project_id=project_id,
                tenant_id=project_tenant_id,
                contribution_key=document_entity_contribution_key(
                    document_id=doc_uuid,
                    chunk_id=chunk_id,
                    entity_type=etype,
                    name=name,
                    context=context,
                ),
                extractor_id=DOCUMENT_ENTITY_PROJECTOR_KEY,
                entity_type=etype,
                entity_name=name,
                entity_properties=props,
                evidence_text=context or chunk_text,
                evidence_locator=document_chunk_source_locator(chunk_id=chunk_id),
                projection_envelope=projection_envelope,
            )
            resolution_contract = resolve_entity_resolution_contract(
                session,
                tenant_id=project_tenant_id,
                project_id=project_id,
                entity_type=etype,
            )
            outcome = project_source_entity_contribution(
                session,
                contribution=contribution,
                merge_with_entity_id=(
                    None
                    if resolution_contract is not None
                    else (match.id if match is not None else None)
                ),
                force_create=match is not None and resolution_contract is not None,
                source_document_id=doc_uuid,
                confidence=projection_envelope.confidence,
                emitter={"kind": "system", "tool_name": "ontology.process_chunk_entities"},
                projection_envelope=projection_envelope,
            )
            if outcome.created:
                created += 1
            elif outcome.merged:
                merged += 1
            else:
                reused += 1
            entity_ids.add(outcome.entity.id)

        mark_projection_stage(
            session,
            projection_run,
            stage="entity_projection",
            status="completed",
            details={"created": created, "merged": merged, "reused": reused},
        )
        profile_summary = materialize_entity_profiles_for_ids(
            session,
            entity_ids,
            actor_id=None,
            generate_llm_summaries=False,
        )
        mark_projection_stage(
            session,
            projection_run,
            stage="profile_consolidation",
            status="completed",
            details={
                "profiles_materialized": profile_summary.profiles_materialized,
                "profiles_refreshed": profile_summary.profiles_refreshed,
                "profiles_reused": profile_summary.profiles_reused,
                "missing_entities": profile_summary.missing_entities,
            },
        )
        mark_projection_stage(
            session,
            projection_run,
            stage="graph_writes",
            status="completed",
            details={"entity_contributions": created + merged + reused},
        )
        mark_projection_stage(
            session,
            projection_run,
            stage="stale_cleanup",
            status="skipped",
            details={"reason": "document contribution cleanup runs at document asset scope"},
        )
        complete_projection_run(
            session,
            projection_run,
            metadata={
                "entities_created": created,
                "entities_merged": merged,
                "entities_reused": reused,
                "relationships": 0,
            },
        )
        session.commit()

    logger.info(
        "Chunk ontology: %d created, %d merged, %d reused, relationships deferred (doc: %s)",
        created,
        merged,
        reused,
        document_title,
    )
    return {"entities_created": created, "entities_merged": merged, "relationships": 0}


async def process_document_entities(
    client: AsyncOpenAI,
    model: str,
    session_factory,
    project_id: uuid.UUID,
    document_id: str,
    document_title: str,
    chunks: list[dict],
    provider: str = "openai",
) -> dict:
    """Process all chunks of a document for entity extraction."""
    totals = {"entities_created": 0, "entities_merged": 0, "relationships": 0}

    for chunk in chunks:
        result = await process_chunk_entities(
            client=client,
            model=model,
            session_factory=session_factory,
            project_id=project_id,
            chunk_text=chunk["content"],
            document_id=document_id,
            document_title=document_title,
            chunk_id=chunk.get("chunk_id"),
            provider=provider,
        )
        totals["entities_created"] += result["entities_created"]
        totals["entities_merged"] += result["entities_merged"]
        totals["relationships"] += result["relationships"]

    logger.info(
        "Document '%s' ontology: %d new, %d merged, %d rels",
        document_title,
        totals["entities_created"],
        totals["entities_merged"],
        totals["relationships"],
    )
    return totals
