"""Single-pass open-vocabulary document extraction.

One LLM read per document produces consolidated entity records + relations (with
polarity, so denials are first-class), via the in-house foundry extractor. Each
extracted entity is bound to the project's defined types at resolution time
(``resolve_extracted_entity_for_write`` + the embedding fallback); unresolved
types are retained as governance observations. Relations become polarity-tagged
contributions and the projected edges are derived from net polarity -- denials
never become edges.

Bounded extraction uses the source contract's selected type definitions in the
prompt and response schema. Unbounded extraction keeps the general vocabulary;
relationships come from the same read rather than a second pass.

Split into submodules by concern: ``single_pass_shared`` (types + leaf
helpers), ``single_pass_entities`` (entity binding), ``single_pass_relationships``
(relation binding + net-polarity projection), and ``single_pass_orchestration``
(per-document funnel + persistence orchestration + parking). This module is the
facade: it re-exports the public surface and owns the async resolver entrypoint
(``materialize_entities``'s ``resolve_fn``).
"""

from __future__ import annotations

import uuid
from typing import Any

from backend.core.ontology.extraction.single_pass_citations import EvidenceLocator
from backend.core.ontology.extraction.single_pass_entities import persist_extracted_entities
from backend.core.ontology.extraction.single_pass_orchestration import (
    extraction_funnel,
    persist_document_extraction,
)
from backend.core.ontology.extraction.single_pass_relationships import (
    DocumentRelationshipResult,
    persist_extracted_relationships,
    project_relation_group,
)
from backend.core.ontology.extraction.single_pass_shared import (
    SINGLE_PASS_EXTRACTOR_KIND,
    DocumentEntityResult,
    _BoundEntity,
    _document_source_header,
    assemble_document_text,
)
from backend.modules.ontology.projection.contract import ProjectionEnvelope


async def resolve_single_pass_document(
    *,
    project_id: uuid.UUID,
    chunks: list[dict[str, Any]],
    session_factory: Any,
    on_progress: Any = None,
    allowed_entity_types: tuple[str, ...] = (),
    allowed_relationship_types: tuple[str, ...] = (),
    project_relationships: bool = True,
    resume_key: str | None = None,
    should_cancel: Any = None,
    max_chunk_tokens: int | None = None,
    projection_envelope: ProjectionEnvelope | None = None,
    extraction_review_mode: str = "off",
) -> dict[str, Any]:
    """``materialize_entities`` resolve_fn: one LLM read per document → entities +
    relationships + denials, with selected ontology definitions supplied for
    bounded extraction and enforced again before graph writes.

    Only the source contract's selected definitions enter a bounded prompt;
    unrestricted extraction retains the stable general prompt. Out-of-scope
    records and relations are parked as raw observations. Every written
    contribution and ``produces`` lineage edge carries a locator citing its
    source chunk and page.

    ``projection_envelope`` is the asset-level projection run's envelope,
    threaded through from ``materialize_entities`` so extraction writes into
    THE one run per document instead of opening a second one.

    ``project_relationships`` carries the contract mode: when False
    (``entities_only``) the single read still happens but only entities persist.

    ``max_chunk_tokens`` is the structural re-chunk window the chunked extractor
    reads per LLM call. When None it falls back to the
    ``extraction_chunk_size_tokens`` setting so the sensor path (which passes no
    metadata) still gets the configured window; a batch threads an explicit
    per-batch snapshot through the dispatch metadata.

    ``extraction_review_mode`` is the project's review switch, read once by the
    caller. ``hold`` stores a successful extraction as a pending review instead
    of persisting it: nothing reaches the graph, and the result reports
    ``held=True`` with zero writes so callers neither fail nor retry it."""

    from backend.config import settings
    from backend.core.llm.client import make_sync_chat_client
    from backend.core.llm.dispatch import get_active_agent
    from backend.core.ontology.extraction.type_scope import extraction_type_scope
    from backend.models.projects.projects import Project
    from backend.modules.asset_graph.assets.document_entity_resolver import validate_llm_base_url
    from backend.modules.document_citations.page_text import load_document_pages
    from backend.modules.ontology.foundry.chunked_extractor import extract_document_chunked
    from backend.modules.ontology.foundry.chunking import word_count_token_estimate
    from backend.modules.ontology.foundry.teacher_trace_storage import (
        persist_teacher_trace_artifact,
    )
    from backend.modules.ontology.vocabulary_resolution import project_type_embedding_context

    if not chunks:
        return {
            "created": 0,
            "merged": 0,
            "relationships": 0,
            "failed_batches": [],
            "run_id": None,
            "entity_types_touched": [],
        }
    document_id = uuid.UUID(str(chunks[0]["document_id"]))
    assembled = assemble_document_text(chunks)
    document_text = assembled.text

    with session_factory() as session:
        # get_active_agent raises RuntimeError when no model is configured.
        agent = get_active_agent(session)
        source_header = _document_source_header(session, document_id)
        validate_llm_base_url(agent.base_url, error_cls=RuntimeError)
        project = session.get(Project, project_id)
        tenant_id = project.tenant_id if project is not None else None
        # Chunk long documents instead of truncating: the chunked extractor reads
        # the whole document (carrying an entity roster across chunks for
        # cross-chunk coreference) so no entities/relations past the per-call cap
        # are dropped. A bigger window means fewer LLM round-trips per document.
        window = (
            max_chunk_tokens
            if max_chunk_tokens is not None
            else int(settings.extraction_chunk_size_tokens)
        )
        type_scope = extraction_type_scope(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            entity_types=allowed_entity_types,
            relationship_types=allowed_relationship_types if project_relationships else (),
        )
        extraction = extract_document_chunked(
            make_sync_chat_client(agent),
            word_count_token_estimate,
            model=agent.model,
            document_id=str(document_id),
            text=document_text,
            provider=agent.provider,
            use_response_schema=agent.provider == "chatgpt_codex",
            max_chunk_tokens=window,
            source_header=source_header,
            on_progress=on_progress,
            type_scope=type_scope,
        )
        teacher_trace_artifact = None
        if projection_envelope is not None:
            teacher_trace_artifact = persist_teacher_trace_artifact(
                tenant_id=tenant_id,
                project_id=project_id,
                document_id=document_id,
                projection_run_id=projection_envelope.run_id,
                extraction=extraction,
            )
            from backend.models.knowledge.ontology_projections import (
                OntologyProjectionRun,
            )

            projection_run = session.get(OntologyProjectionRun, projection_envelope.run_id)
            if projection_run is None:
                raise RuntimeError("teacher trace persisted but projection run is missing")
            projection_run.metadata_json = {
                **(projection_run.metadata_json or {}),
                "teacher_trace_artifact": teacher_trace_artifact,
            }
            session.add(projection_run)
            session.flush()
        if extraction.extraction_state == "failed":
            session.commit()
            note = extraction.notes or "extraction failed with no complete parseable output"
            return {
                "created": 0,
                "merged": 0,
                "relationships": 0,
                "failed_batches": [f"extraction_failed: {note[:300]}"],
                "run_id": (
                    str(projection_envelope.run_id) if projection_envelope is not None else None
                ),
                "entity_types_touched": [],
                "teacher_trace_artifact": teacher_trace_artifact,
            }
        from backend.modules.ontology.extraction_review.settings import (
            EXTRACTION_REVIEW_MODE_HOLD,
        )

        if extraction_review_mode == EXTRACTION_REVIEW_MODE_HOLD:
            from backend.modules.ontology.extraction_review.hold import (
                hold_document_extraction,
            )

            review = hold_document_extraction(
                session,
                tenant_id=tenant_id,
                project_id=project_id,
                document_id=document_id,
                extraction=extraction,
                projection_run_id=(
                    projection_envelope.run_id if projection_envelope is not None else None
                ),
                allowed_entity_types=allowed_entity_types,
                allowed_relationship_types=allowed_relationship_types,
                project_relationships=project_relationships,
            )
            session.commit()
            return {
                "created": 0,
                "merged": 0,
                "relationships": 0,
                "failed_batches": [],
                "run_id": (
                    str(projection_envelope.run_id) if projection_envelope is not None else None
                ),
                "entity_types_touched": [],
                "held": True,
                "review_id": str(review.id),
                "records_held": review.records_count,
                "relations_held": review.relations_count,
                "teacher_trace_artifact": teacher_trace_artifact,
            }
        from backend.modules.ontology.extraction_review.hold import supersede_pending_reviews

        # Written directly, this extraction replaces any review still pending
        # from when the project held extraction.
        supersede_pending_reviews(session, project_id=project_id, document_id=document_id)
        embedding = project_type_embedding_context(
            session, tenant_id=tenant_id, project_id=project_id
        )

        def _page_texts(pages: tuple[int, ...]) -> dict[int, str]:
            loaded = load_document_pages(session, document_id=document_id, page_numbers=pages)
            return {number: page.text for number, page in loaded.items()}

        result = persist_document_extraction(
            session,
            project_id=project_id,
            tenant_id=tenant_id,
            document_id=document_id,
            extraction=extraction,
            embedding=embedding,
            project_relationships=project_relationships,
            projection_envelope=projection_envelope,
            evidence_locator=EvidenceLocator(assembled, _page_texts),
            allowed_entity_types=allowed_entity_types,
            allowed_relationship_types=allowed_relationship_types,
        )
        if teacher_trace_artifact is not None:
            result["teacher_trace_artifact"] = teacher_trace_artifact
        session.commit()
    # A categorically failed extraction (unparseable response, provider error)
    # must be LOUD: surface it through failed_batches so the projection run
    # reports partial/failed instead of a clean zero-entity success.
    if extraction.notes:
        result["extraction_notes"] = extraction.notes[:500]
    return result


__all__ = [
    "SINGLE_PASS_EXTRACTOR_KIND",
    "DocumentEntityResult",
    "DocumentRelationshipResult",
    "_BoundEntity",
    "assemble_document_text",
    "extraction_funnel",
    "persist_document_extraction",
    "persist_extracted_entities",
    "persist_extracted_relationships",
    "project_relation_group",
    "resolve_single_pass_document",
]
