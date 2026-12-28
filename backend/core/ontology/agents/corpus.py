"""Corpus batch processing for agentic entity resolution with semantic search.

The compatibility exports (constants, candidate-matching aliases) live in
``semantic`` so older imports keep working while this module owns the
corpus-processing implementation.
"""

import logging
import uuid
from typing import Any

from openai import AsyncOpenAI

import backend.core.ontology.agents.candidates as _agent_candidates
from backend.core.embeddings.base import EmbeddingProvider
from backend.core.ontology.agents.corpus_finalize import finalize_chunk_projection
from backend.core.ontology.agents.llm_resolution import resolve_with_candidates
from backend.core.ontology.agents.source_ids import coerce_chunk_uuid, coerce_document_uuid
from backend.core.ontology.extraction.entities import extract_entities_from_chunk
from backend.core.ontology.extraction.normalization import resolve_extracted_entity_for_write
from backend.core.ontology.provenance.properties import document_chunk_source_locator
from backend.core.vectors.base import VectorStore
from backend.models.knowledge.entities import Entity
from backend.modules.assets import AssetKind
from backend.modules.lineage import latest_materialization
from backend.modules.ontology.asset_contracts.service import resolve_entity_resolution_contract
from backend.modules.ontology.document_projectors.entity import (
    DOCUMENT_ENTITY_PROJECTOR_KEY,
    document_entity_projector_id,
    document_entity_write_scope,
)
from backend.modules.ontology.entity_profiles.service import materialize_entity_profile
from backend.modules.ontology.project_ontology.extension import effective_ontology_schema
from backend.modules.ontology.projection.contract import (
    ProjectionContractError,
    start_projection_run,
)
from backend.modules.ontology.projection.runner import DEFAULT_PROJECTION_STAGE_ORDER
from backend.modules.ontology.source_entities.contributions import (
    document_entity_contribution_key,
    project_source_entity_contribution,
    upsert_source_entity_contribution,
)

logger = logging.getLogger(__name__)

BATCH_SIZE = 5
ENTITY_COLLECTION = "entity_embeddings"

_candidate_trace = _agent_candidates._candidate_trace
_comparable_types_or_none = _agent_candidates.comparable_types_or_none
_direct_live_entity_candidates = _agent_candidates._direct_live_entity_candidates
_embed_entity = _agent_candidates._embed_entity
_filter_live_entity_candidates = _agent_candidates._filter_live_entity_candidates
_merge_candidate_lists = _agent_candidates._merge_candidate_lists
_normalize_entity_name = _agent_candidates._normalize_entity_name
_search_entity_candidates = _agent_candidates._search_entity_candidates


async def process_corpus_semantic(
    client: AsyncOpenAI,
    model: str,
    embedder: EmbeddingProvider,
    vectors: VectorStore,
    session_factory,
    project_id: uuid.UUID,
    chunks: list[dict],
    on_progress=None,
    provider: str = "openai",
) -> dict:
    """Process all chunks with semantic entity resolution.

    For each batch:
    1. Extract entities from chunks (LLM)
    2. Semantic search registry for each extracted entity
    3. Resolve matches with LLM + top candidates
    4. Create/merge entities, embed profiles
    """
    from backend.models.projects.projects import get_project_tenant_id

    await vectors.ensure_collection(ENTITY_COLLECTION, embedder.dimension())

    with session_factory() as session:
        schema = effective_ontology_schema(session, project_id=project_id)
        project_tenant_id = get_project_tenant_id(session, project_id)

    totals = {"created": 0, "merged": 0, "reused": 0, "relationships": 0}

    for batch_idx in range(0, len(chunks), BATCH_SIZE):
        batch = chunks[batch_idx : batch_idx + BATCH_SIZE]
        batch_num = batch_idx // BATCH_SIZE + 1

        for chunk in batch:
            chunk_text = chunk["content"]
            doc_title = chunk.get("document_title", "")
            doc_id = chunk.get("document_id", "")

            # Step 1: Extract entities from this chunk
            extraction = await extract_entities_from_chunk(
                client=client,
                model=model,
                chunk_text=chunk_text,
                schema=schema,
                document_title=doc_title,
                provider=provider,
            )

            raw_entities = extraction.get("entities", [])
            with session_factory() as session:
                doc_uuid = coerce_document_uuid(doc_id)
                chunk_uuid = coerce_chunk_uuid(chunk.get("chunk_id"))
                chunk_created = 0
                chunk_merged = 0
                chunk_reused = 0
                if raw_entities and doc_uuid is None:
                    raise ProjectionContractError(
                        "agent ontology projection requires a valid source document_id"
                    )
                projection_run = None
                projection_envelope = None
                if raw_entities:
                    if doc_uuid is None:
                        raise ProjectionContractError(
                            "agent ontology projection requires a valid source document_id"
                        )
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
                        source_locator=document_chunk_source_locator(chunk_id=chunk_uuid),
                        trigger_kind="agent_document_extraction",
                        projector_id=document_entity_projector_id(doc_uuid),
                        write_scope=document_entity_write_scope(doc_uuid),
                        metadata={
                            "entity_projector_key": DOCUMENT_ENTITY_PROJECTOR_KEY,
                            "document_title": doc_title,
                            "chunk_id": str(chunk_uuid) if chunk_uuid else None,
                            "provider": provider,
                            "projection_stage_order": list(DEFAULT_PROJECTION_STAGE_ORDER),
                        },
                        stage_statuses={
                            "entity_projection": {"status": "running"},
                            "entity_resolution": {"status": "pending"},
                            "profile_consolidation": {"status": "pending"},
                            "deterministic_relationship_projection": {"status": "skipped"},
                            "inferred_relationship_projection": {"status": "skipped"},
                            "review_decisions": {"status": "pending"},
                            "graph_writes": {"status": "pending"},
                            "stale_cleanup": {"status": "skipped"},
                        },
                    )
                if not raw_entities:
                    continue
                if doc_uuid is None or projection_envelope is None or projection_run is None:
                    raise ProjectionContractError(
                        "agent ontology projection requires a source-bound envelope"
                    )
                chunk_resolution_blocked = False
                chunk_resolution_decisions: list[str] = []
                chunk_resolution_attempts: list[dict[str, Any]] = []
                for raw in raw_entities:
                    canonical = resolve_extracted_entity_for_write(
                        session,
                        tenant_id=project_tenant_id,
                        project_id=project_id,
                        raw_entity=raw,
                        source_asset_kind=AssetKind.DOCUMENT,
                        source_asset_id=doc_uuid,
                        source_locator=document_chunk_source_locator(chunk_id=chunk_uuid),
                        source_materialization_id=(
                            source_materialization.id if source_materialization else None
                        ),
                        projection_run_id=projection_run.id,
                        extractor={"kind": "semantic_corpus_entities", "provider": provider},
                    )
                    if canonical is None:
                        continue
                    name = canonical.name
                    etype = canonical.entity_type
                    props = canonical.properties
                    context = canonical.context
                    raw_for_resolution = canonical.as_raw_entity()

                    # Step 2: Search for candidates. Exact live SQL matches come
                    # first so legal names and aliases do not depend on vector recall.
                    # Candidates are drawn from the type's comparable rigid family,
                    # so a differently-typed same-real-world entity can surface.
                    comparable_types = _comparable_types_or_none(
                        session,
                        tenant_id=project_tenant_id,
                        project_id=project_id,
                        entity_type=etype,
                    )
                    direct_candidates = _direct_live_entity_candidates(
                        session,
                        project_id=project_id,
                        tenant_id=project_tenant_id,
                        entity_type=etype,
                        entity_name=name,
                        comparable_types=comparable_types,
                    )
                    direct_candidate_ids = {
                        str(candidate.get("entity_id") or "") for candidate in direct_candidates
                    }
                    semantic_candidates = await _search_entity_candidates(
                        embedder,
                        vectors,
                        project_id,
                        entity_name=name,
                        entity_context=context,
                        entity_type=etype,
                        tenant_id=project_tenant_id,
                        comparable_types=comparable_types,
                    )
                    semantic_candidates = await _filter_live_entity_candidates(
                        session,
                        vectors,
                        semantic_candidates,
                        project_id=project_id,
                        tenant_id=project_tenant_id,
                        entity_type=etype,
                        comparable_types=comparable_types,
                    )
                    candidates = _merge_candidate_lists(direct_candidates, semantic_candidates)
                    attempt_trace: dict[str, Any] = {
                        "name": name,
                        "entity_type": etype,
                        "context": context,
                        "direct_candidate_count": len(direct_candidates),
                        "semantic_candidate_count": len(semantic_candidates),
                        "candidate_count": len(candidates),
                        "candidates": [
                            _candidate_trace(
                                candidate,
                                source=(
                                    "direct"
                                    if str(candidate.get("entity_id") or "") in direct_candidate_ids
                                    else "vector"
                                ),
                            )
                            for candidate in candidates
                        ],
                    }

                    # Step 3: LLM resolution with candidates
                    match_id = await resolve_with_candidates(
                        client,
                        model,
                        raw_for_resolution,
                        candidates,
                        chunk_text,
                        provider=provider,
                    )
                    attempt_trace["llm_match_id"] = match_id

                    if match_id:
                        existing = session.get(Entity, uuid.UUID(match_id))
                        if existing is not None and existing.archived_at is not None:
                            await vectors.delete([str(existing.id)])
                            existing = None
                        if existing:
                            resolution_contract = resolve_entity_resolution_contract(
                                session,
                                tenant_id=project_tenant_id,
                                project_id=project_id,
                                entity_type=etype,
                            )
                            llm_merge_allowed = resolution_contract is not None
                            attempt_trace["resolution_contract"] = (
                                resolution_contract.to_dict()
                                if resolution_contract is not None
                                else None
                            )
                            if llm_merge_allowed:
                                contribution = upsert_source_entity_contribution(
                                    session,
                                    project_id=project_id,
                                    tenant_id=project_tenant_id,
                                    contribution_key=document_entity_contribution_key(
                                        document_id=doc_uuid,
                                        chunk_id=chunk_uuid,
                                        entity_type=etype,
                                        name=name,
                                        context=context,
                                    ),
                                    extractor_id=DOCUMENT_ENTITY_PROJECTOR_KEY,
                                    entity_type=etype,
                                    entity_name=name,
                                    entity_properties=props,
                                    evidence_text=context,
                                    evidence_locator=document_chunk_source_locator(
                                        chunk_id=chunk_uuid
                                    ),
                                    projection_envelope=projection_envelope,
                                )
                                outcome = project_source_entity_contribution(
                                    session,
                                    contribution=contribution,
                                    force_create=True,
                                    source_document_id=doc_uuid,
                                    confidence=0.6,
                                    emitter={
                                        "kind": "agent",
                                        "tool_name": "process_corpus_semantic",
                                    },
                                    projection_envelope=projection_envelope,
                                )
                                entity = outcome.entity
                                attempt_trace["candidate_entity_id"] = str(existing.id)
                                attempt_trace["decision_status"] = "deferred_to_contract"
                                totals["created"] += 1
                                chunk_created += 1
                                attempt_trace["outcome"] = "created_for_contract_resolution"

                                session.refresh(entity)
                                profile = materialize_entity_profile(
                                    session, entity, generate_llm_summary=True
                                )
                                await _embed_entity(
                                    embedder,
                                    vectors,
                                    entity,
                                    project_id,
                                    tenant_id=project_tenant_id,
                                    profile=profile,
                                )
                                chunk_resolution_attempts.append(attempt_trace)
                                continue

                    contribution = upsert_source_entity_contribution(
                        session,
                        project_id=project_id,
                        tenant_id=project_tenant_id,
                        contribution_key=document_entity_contribution_key(
                            document_id=doc_uuid,
                            chunk_id=chunk_uuid,
                            entity_type=etype,
                            name=name,
                            context=context,
                        ),
                        extractor_id=DOCUMENT_ENTITY_PROJECTOR_KEY,
                        entity_type=etype,
                        entity_name=name,
                        entity_properties=props,
                        evidence_text=context,
                        evidence_locator=document_chunk_source_locator(chunk_id=chunk_uuid),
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
                        force_create=resolution_contract is not None,
                        source_document_id=doc_uuid,
                        emitter={"kind": "agent", "tool_name": "process_corpus_semantic"},
                        projection_envelope=projection_envelope,
                    )
                    entity = outcome.entity
                    profile = materialize_entity_profile(session, entity, generate_llm_summary=True)
                    # Embed the new entity profile
                    await _embed_entity(
                        embedder,
                        vectors,
                        entity,
                        project_id,
                        tenant_id=project_tenant_id,
                        profile=profile,
                    )
                    if outcome.created:
                        totals["created"] += 1
                        chunk_created += 1
                    elif outcome.merged:
                        totals["merged"] += 1
                        chunk_merged += 1
                    else:
                        totals["reused"] += 1
                        chunk_reused += 1
                    attempt_trace["outcome"] = (
                        "created"
                        if outcome.created
                        else "merged_by_contribution"
                        if outcome.merged
                        else "reused_contribution"
                    )
                    attempt_trace["entity_id"] = str(entity.id)
                    chunk_resolution_attempts.append(attempt_trace)

                finalize_chunk_projection(
                    session,
                    projection_run=projection_run,
                    chunk_created=chunk_created,
                    chunk_merged=chunk_merged,
                    chunk_reused=chunk_reused,
                    chunk_resolution_decisions=chunk_resolution_decisions,
                    chunk_resolution_blocked=chunk_resolution_blocked,
                    chunk_resolution_attempts=chunk_resolution_attempts,
                )

        logger.info(
            "Batch %d: total %d created, %d merged, %d reused, relationships deferred",
            batch_num,
            totals["created"],
            totals["merged"],
            totals["reused"],
        )

        if on_progress:
            on_progress(batch_idx + len(batch), len(chunks), totals["created"] + totals["merged"])

    logger.info(
        "Corpus complete: %d created, %d merged, %d reused, relationships deferred",
        totals["created"],
        totals["merged"],
        totals["reused"],
    )
    return totals
