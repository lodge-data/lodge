"""Single-pass extractor: per-document funnel, top-level persistence
orchestration, and parking of dropped/unparsed extractor output.

Split out of ``single_pass.py``; see that module for the extractor overview.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session, col

from backend.core.ontology.extraction.single_pass_citations import EvidenceLocator
from backend.core.ontology.extraction.single_pass_entities import persist_extracted_entities
from backend.core.ontology.extraction.single_pass_relationships import (
    RELATION_DROP_ENDPOINT_UNBOUND,
    RELATION_DROP_OUT_OF_SCOPE,
    RELATION_DROP_PREDICATE_UNRESOLVED,
    RELATION_DROP_SELF_LOOP,
    DocumentRelationshipResult,
    persist_extracted_relationships,
)
from backend.core.ontology.extraction.single_pass_shared import (
    SINGLE_PASS_EXTRACTOR_KIND,
    DocumentEntityResult,
    normalized_type_scope,
)
from backend.modules.assets import AssetKind
from backend.modules.ontology.foundry.records import DocumentExtraction
from backend.modules.ontology.projection.contract import (
    PROJECTION_RUN_STATUS_COMPLETED,
    PROJECTION_RUN_STATUS_FAILED,
    ProjectionEnvelope,
    complete_projection_run,
    start_projection_run,
)
from backend.modules.ontology.projection.stamping import stamp_projection_run_funnel
from backend.modules.ontology.vocabulary_resolution.type_embeddings import TypeEmbeddingContext

#: Raw-observation kind for records outside the source contract's entity types.
ENTITY_OUT_OF_SCOPE_OBSERVATION_KIND = "entity_type_out_of_scope"


def extraction_funnel(
    extraction: DocumentExtraction,
    entity_result: DocumentEntityResult,
    relationship_result: DocumentRelationshipResult,
) -> dict[str, Any]:
    """The per-document pipeline funnel: what came out of the extractor, what
    parsed, what bound to defined types, and what landed in the graph, with the
    drop count at every stage. Persisted into the run's ``metadata_json`` and
    (for the integer stages) stamped onto dedicated run columns."""

    return {
        "records_extracted": len(extraction.records) + len(extraction.unparsed_records),
        "records_parsed": len(extraction.records),
        "entities_bound": entity_result.entities_bound,
        "entities_unbound": entity_result.entities_unresolved,
        "entities_out_of_scope": len(entity_result.out_of_scope),
        "relations_extracted": len(extraction.relations) + len(extraction.unparsed_relations),
        "relations_parsed": len(extraction.relations),
        "relations_dropped_unbound": relationship_result.relations_skipped_unbound,
        "relations_dropped_unresolved": relationship_result.relations_unresolved,
        "relations_dropped_out_of_scope": relationship_result.relations_out_of_scope,
        "relations_rejected_self_loop": relationship_result.relations_rejected_self_loop,
        "edges_created": relationship_result.edges_created,
        "denials_recorded": relationship_result.denials_recorded,
        "edges_flagged_review": relationship_result.edges_flagged_review,
        "extraction_state": str(extraction.extraction_state),
        "notes": (extraction.notes or "")[:500],
    }


def persist_document_extraction(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    document_id: uuid.UUID,
    extraction: DocumentExtraction,
    embedding: TypeEmbeddingContext | None,
    project_relationships: bool = True,
    projection_envelope: ProjectionEnvelope | None = None,
    evidence_locator: EvidenceLocator | None = None,
    allowed_entity_types: tuple[str, ...] = (),
    allowed_relationship_types: tuple[str, ...] = (),
) -> dict[str, Any]:
    """Persist one document's extraction: bind + write entities, then derive
    relationships/denials. Pure of any LLM dependency, so the whole
    orchestration is testable with a canned ``DocumentExtraction``. Returns the
    ``materialize_entities`` resolve-result shape (plus diagnostics + funnel).

    ``projection_envelope`` is the asset-level run's envelope: extraction writes
    exactly ONE projection run per document, owned by ``materialize_entities``
    and completed there. When a caller provides no envelope (scripts, direct
    persistence), this function opens its own run and COMPLETES it before
    returning -- a projection run must never be left in ``running``.

    ``project_relationships`` mirrors the ontology contract mode: an
    ``entities_only`` contract still extracts relationships in the single read
    (the LLM call is indivisible) but does not project them as edges/denials, so
    the relationship persistence pass is skipped entirely.

    ``allowed_entity_types`` / ``allowed_relationship_types`` are the source
    contract's type scope (empty or ``*`` means unrestricted). Records and
    relations that bind to a defined type outside the scope are not written;
    they are parked as raw observations (``entity_type_out_of_scope`` and
    ``relation_relationship_type_out_of_scope``) for governance review.
    ``evidence_locator`` cites written evidence back to its chunk and page."""

    from backend.modules.ontology.document_projectors.entity import (
        document_entity_projector_id,
        document_entity_write_scope,
    )

    owns_run = projection_envelope is None
    run = None
    if projection_envelope is None:
        run, projection_envelope = start_projection_run(
            session,
            project_id=project_id,
            tenant_id=tenant_id,
            source_asset_kind=AssetKind.DOCUMENT,
            source_asset_id=document_id,
            trigger_kind="single_pass_extraction",
            projector_id=document_entity_projector_id(document_id),
            write_scope=document_entity_write_scope(document_id),
            metadata={
                "extractor": SINGLE_PASS_EXTRACTOR_KIND,
                "model": str(extraction.extractor.get("model", "")),
                "prompt_version": str(extraction.extractor.get("prompt_version", "")),
            },
        )
    entity_result = persist_extracted_entities(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        document_id=document_id,
        extraction=extraction,
        projection_envelope=projection_envelope,
        embedding=embedding,
        evidence_locator=evidence_locator,
        allowed_entity_types=normalized_type_scope(allowed_entity_types),
    )
    if project_relationships:
        relationship_result = persist_extracted_relationships(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            document_id=document_id,
            extraction=extraction,
            bound_by_record_id=entity_result.bound_by_record_id,
            projection_envelope=projection_envelope,
            embedding=embedding,
            evidence_locator=evidence_locator,
            allowed_relationship_types=normalized_type_scope(allowed_relationship_types),
        )
    else:
        relationship_result = DocumentRelationshipResult()
    items_parked = park_unparsed_extraction_items(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        document_id=document_id,
        extraction=extraction,
        projection_run_id=projection_envelope.run_id,
    )
    items_parked += park_dropped_relations(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        document_id=document_id,
        extraction=extraction,
        dropped_relations=relationship_result.dropped_relations,
        projection_run_id=projection_envelope.run_id,
    )
    items_parked += park_out_of_scope_entities(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        document_id=document_id,
        extraction=extraction,
        out_of_scope=entity_result.out_of_scope,
        projection_run_id=projection_envelope.run_id,
    )
    funnel = extraction_funnel(extraction, entity_result, relationship_result)
    if owns_run and run is not None:
        # Standalone callers own the run lifecycle here: stamp the funnel and
        # complete it honestly (failed extraction output -> failed run).
        failed = extraction.extraction_state == "failed"
        stamp_projection_run_funnel(run, funnel)
        complete_projection_run(
            session,
            run,
            status=PROJECTION_RUN_STATUS_FAILED if failed else PROJECTION_RUN_STATUS_COMPLETED,
            failure_summary=(
                (extraction.notes or "extraction failed with no parseable output")[:500]
                if failed
                else None
            ),
            metadata={"funnel": funnel, "items_parked": items_parked},
        )
    # The set of defined types this document's extracted entities bound to; the
    # asset dispatches learned resolution per touched type after extraction.
    entity_types_touched = sorted(
        {bound.entity_type for bound in entity_result.bound_by_record_id.values()}
    )
    # The materialize_entities resolver contract: created / merged / relationships
    # / failed_batches / run_id. Extra diagnostics ride along harmlessly.
    return {
        "created": entity_result.entities_created,
        "merged": entity_result.entities_merged,
        "relationships": relationship_result.edges_created,
        "failed_batches": [],
        "run_id": str(projection_envelope.run_id),
        "entity_types_touched": entity_types_touched,
        "entities_unresolved": entity_result.entities_unresolved,
        "entities_out_of_scope": len(entity_result.out_of_scope),
        "denials_recorded": relationship_result.denials_recorded,
        "edges_flagged_review": relationship_result.edges_flagged_review,
        "relations_unresolved": relationship_result.relations_unresolved,
        "relations_skipped_unbound": relationship_result.relations_skipped_unbound,
        "relations_out_of_scope": relationship_result.relations_out_of_scope,
        "items_parked": items_parked,
        "funnel": funnel,
    }


def park_unparsed_extraction_items(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    document_id: uuid.UUID,
    extraction: DocumentExtraction,
    projection_run_id: uuid.UUID | None,
) -> int:
    """Persist extractor output that failed validation as raw observations.

    Dropped items are pipeline data: parking the verbatim payloads (with the
    validation reason) makes them re-parseable after a tolerance fix WITHOUT
    paying for a new extraction, and gives governance a place to see them.
    """

    items: list[tuple[str, str, dict[str, Any], str]] = []
    for kind, entries in (
        ("record_parse_failure", extraction.unparsed_records),
        ("relation_parse_failure", extraction.unparsed_relations),
    ):
        for entry in entries:
            item = entry.get("item") if isinstance(entry, dict) else None
            item = item if isinstance(item, dict) else {}
            raw_name = str(
                item.get("predicate")
                or item.get("canonical_name")
                or item.get("subject")
                or "unparsed"
            )
            entry_value = entry if isinstance(entry, dict) else {"item": entry}
            items.append((kind, raw_name, entry_value, str(item.get("evidence_context") or "")))
    return _park_document_observations(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        document_id=document_id,
        extraction=extraction,
        projection_run_id=projection_run_id,
        kinds=("record_parse_failure", "relation_parse_failure"),
        items=items,
    )


def park_dropped_relations(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    document_id: uuid.UUID,
    extraction: DocumentExtraction,
    dropped_relations: list[dict[str, Any]],
    projection_run_id: uuid.UUID | None,
) -> int:
    """Persist relations that parsed but failed BINDING as raw observations.

    Two failure classes, each re-bindable without a new extraction:
    ``endpoint_unbound`` (subject/object record never became an entity) and
    ``predicate_unresolved`` (no relationship type matched the predicate).
    The predicate is the observation name so the triage queue groups drops
    by what a vocabulary/alias fix would recover.
    """

    items = [
        (
            f"relation_{dropped.get('reason', 'dropped')}",
            str(dropped.get("predicate") or "unknown"),
            dropped,
            str(dropped.get("evidence_context") or ""),
        )
        for dropped in dropped_relations
    ]
    return _park_document_observations(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        document_id=document_id,
        extraction=extraction,
        projection_run_id=projection_run_id,
        kinds=(
            f"relation_{RELATION_DROP_ENDPOINT_UNBOUND}",
            f"relation_{RELATION_DROP_PREDICATE_UNRESOLVED}",
            f"relation_{RELATION_DROP_OUT_OF_SCOPE}",
            f"relation_{RELATION_DROP_SELF_LOOP}",
        ),
        items=items,
    )


def park_out_of_scope_entities(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    document_id: uuid.UUID,
    extraction: DocumentExtraction,
    out_of_scope: list[dict[str, Any]],
    projection_run_id: uuid.UUID | None,
) -> int:
    """Persist records outside the contract's entity types as raw observations.

    The resolved type is the observation name so the triage queue groups them
    by what widening the contract would admit; the verbatim record (name,
    attributes, evidence and its locator) rides in ``raw_value``.
    """

    items = [
        (
            ENTITY_OUT_OF_SCOPE_OBSERVATION_KIND,
            str(record.get("resolved_entity_type") or "unknown"),
            record,
            str(record.get("evidence_context") or ""),
        )
        for record in out_of_scope
    ]
    return _park_document_observations(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        document_id=document_id,
        extraction=extraction,
        projection_run_id=projection_run_id,
        kinds=(ENTITY_OUT_OF_SCOPE_OBSERVATION_KIND,),
        items=items,
    )


def _park_document_observations(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    document_id: uuid.UUID,
    extraction: DocumentExtraction,
    projection_run_id: uuid.UUID | None,
    kinds: tuple[str, ...],
    items: list[tuple[str, str, dict[str, Any], str]],
) -> int:
    """Shared parking writer: replace-then-insert this document's rows for the
    given observation kinds.

    A re-extraction supersedes the document's previous drop set, so prior rows
    for these kinds are DELETED first: without that, every corpus re-run would
    append a duplicate copy of every still-dropped item (parked rows have no
    other purge path until an operator resolves them).
    """

    from sqlalchemy import delete as sa_delete

    from backend.models.knowledge.ontology_resolution_observations import (
        OntologyRawObservation,
    )

    session.execute(
        sa_delete(OntologyRawObservation).where(
            col(OntologyRawObservation.project_id) == project_id,
            col(OntologyRawObservation.source_asset_kind) == AssetKind.DOCUMENT,
            col(OntologyRawObservation.source_asset_id) == document_id,
            col(OntologyRawObservation.observation_kind).in_(kinds),
        )
    )
    provenance = {
        "kind": SINGLE_PASS_EXTRACTOR_KIND,
        "model": str(extraction.extractor.get("model", "")),
        "prompt_version": str(extraction.extractor.get("prompt_version", "")),
    }
    for kind, raw_name, raw_value, context in items:
        name = raw_name[:512]
        session.add(
            OntologyRawObservation(
                tenant_id=tenant_id,
                project_id=project_id,
                observation_kind=kind,
                raw_name=name,
                normalized_name=name.strip().lower()[:512],
                raw_value=raw_value,
                context=context[:2000],
                source_asset_kind=AssetKind.DOCUMENT,
                source_asset_id=document_id,
                projection_run_id=projection_run_id,
                extractor=provenance,
            )
        )
    session.flush()
    return len(items)


__all__ = [
    "extraction_funnel",
    "persist_document_extraction",
    "park_unparsed_extraction_items",
    "park_dropped_relations",
    "park_out_of_scope_entities",
    "ENTITY_OUT_OF_SCOPE_OBSERVATION_KIND",
]
