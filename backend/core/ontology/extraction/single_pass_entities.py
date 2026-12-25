"""Single-pass extractor: bind extracted entity records to defined types +
persist them through the canonical source-facts path.

Split out of ``single_pass.py``; see that module for the extractor overview.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session

from backend.core.ontology.extraction.normalization import (
    CanonicalExtractedEntity,
    resolve_extracted_entity_for_write,
)
from backend.core.ontology.extraction.single_pass_citations import (
    EvidenceLocator,
    entity_locators,
)
from backend.core.ontology.extraction.single_pass_shared import (
    SINGLE_PASS_EXTRACTOR_KIND,
    DocumentEntityResult,
    _BoundEntity,
    _entity_context,
)
from backend.models.knowledge.entities import Entity
from backend.modules.assets import AssetKind
from backend.modules.ontology.foundry.records import DocumentExtraction
from backend.modules.ontology.projection.contract import ProjectionEnvelope
from backend.modules.ontology.source_entities.contributions import (
    document_entity_contribution_key,
    project_source_entity_contribution,
    upsert_source_entity_contribution,
)
from backend.modules.ontology.vocabulary_resolution.type_embeddings import TypeEmbeddingContext


def persist_extracted_entities(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    document_id: uuid.UUID,
    extraction: DocumentExtraction,
    projection_envelope: ProjectionEnvelope,
    embedding: TypeEmbeddingContext | None,
    evidence_locator: EvidenceLocator | None = None,
    allowed_entity_types: frozenset[str] = frozenset(),
) -> DocumentEntityResult:
    """Bind each extracted entity record to a defined type and persist it.

    Open-vocab records whose type does not resolve are left as
    ``OntologyRawObservation`` evidence (governance review) and skipped here.
    When ``allowed_entity_types`` is non-empty (the source contract's scope), a
    record that binds to a type outside it is not written either: it is
    returned in ``out_of_scope`` for the caller to park as a raw observation.
    ``evidence_locator`` cites each record back to its chunk and page.
    Returns the record_id -> entity map relations need to wire their endpoints.
    """

    result = DocumentEntityResult()
    extractor_provenance = {
        "kind": SINGLE_PASS_EXTRACTOR_KIND,
        "prompt_version": str(extraction.extractor.get("prompt_version", "")),
        "model": str(extraction.extractor.get("model", "")),
    }
    for record in extraction.records:
        locators = entity_locators(evidence_locator, record) if evidence_locator is not None else []
        primary_locator = locators[0] if locators else None
        canonical = resolve_extracted_entity_for_write(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            raw_entity={
                "name": record.canonical_name,
                "type": record.entity_type,
                "properties": dict(record.attributes or {}),
                "context": _entity_context(record),
            },
            source_asset_kind=AssetKind.DOCUMENT,
            source_asset_id=document_id,
            source_locator=primary_locator,
            projection_run_id=projection_envelope.run_id,
            extractor=extractor_provenance,
            embedding=embedding,
        )
        if canonical is None:
            result.entities_unresolved += 1
            continue
        if allowed_entity_types and canonical.entity_type.lower() not in allowed_entity_types:
            result.out_of_scope.append(
                _out_of_scope_payload(
                    record,
                    resolved_entity_type=canonical.entity_type,
                    allowed_entity_types=allowed_entity_types,
                    evidence_locator=primary_locator,
                )
            )
            continue
        entity, created = _project_extracted_entity(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            document_id=document_id,
            canonical=canonical,
            extractor_provenance=extractor_provenance,
            projection_envelope=projection_envelope,
            locators=locators,
        )
        result.bound_by_record_id[record.record_id] = _BoundEntity(
            entity=entity, entity_type=canonical.entity_type
        )
        if created:
            result.entities_created += 1
        else:
            result.entities_merged += 1
    return result


def _out_of_scope_payload(
    record: Any,
    *,
    resolved_entity_type: str,
    allowed_entity_types: frozenset[str],
    evidence_locator: dict[str, Any] | None,
) -> dict[str, Any]:
    """The verbatim record plus why it was not written, parked for review."""

    return {
        "reason": "entity_type_out_of_scope",
        "record_id": str(record.record_id),
        "canonical_name": str(record.canonical_name),
        "entity_type": str(record.entity_type),
        "resolved_entity_type": resolved_entity_type,
        "allowed_entity_types": sorted(allowed_entity_types),
        "aliases": [str(alias) for alias in (record.aliases or [])],
        "attributes": dict(record.attributes or {}),
        "evidence_context": _entity_context(record),
        "evidence_locator": evidence_locator,
    }


def _project_extracted_entity(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    document_id: uuid.UUID,
    canonical: CanonicalExtractedEntity,
    extractor_provenance: dict[str, str],
    projection_envelope: ProjectionEnvelope,
    locators: list[dict[str, Any]] | None = None,
) -> tuple[Entity, bool]:
    """Persist one bound record through the canonical source-facts path.

    ``upsert_source_entity_contribution`` + ``project_source_entity_contribution``
    use the same machinery as other extraction paths: they write the
    ontology_entity_contributions source fact, the entity_document_contributions
    attribution, and per-property provenance (canonical_name claim included),
    and they create-or-merge the canonical entity (same-document exact-name
    reuse for non-person types; cross-document merges only on hard-identifier
    evidence, fuzzy merging stays with the resolution engine). All of it is
    consumed by ``cleanup_document_entity_contributions`` on re-extraction,
    which is what makes re-running a document convergent instead of inflating
    counts. The contribution's evidence locator is the record's first located
    citation; one ``produces`` lineage edge is recorded per distinct citation
    (chunk, page, offsets), or a single asset-level edge when nothing located.
    """

    from backend.modules.lineage import record_edge

    contribution = upsert_source_entity_contribution(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        contribution_key=document_entity_contribution_key(
            document_id=document_id,
            chunk_id=None,
            entity_type=canonical.entity_type,
            name=str(canonical.name)[:512],
            context=canonical.context or "",
        ),
        extractor_id=SINGLE_PASS_EXTRACTOR_KIND,
        entity_type=canonical.entity_type,
        entity_name=str(canonical.name)[:512],
        entity_properties=canonical.properties,
        evidence_text=canonical.context,
        evidence_locator=locators[0] if locators else None,
        projection_envelope=projection_envelope,
    )
    projected = project_source_entity_contribution(
        session,
        contribution=contribution,
        projection_envelope=projection_envelope,
        source_document_id=document_id,
        emitter=extractor_provenance,
    )
    # The contribution/entity name columns bound overlong LLM names at 512;
    # preserve the full untruncated form in the unbounded aliases array
    # (never-drop) exactly like create_entity's own contract.
    full_name = str(canonical.name)
    if len(full_name) > 512 and full_name not in (projected.entity.aliases or []):
        projected.entity.aliases = [*(projected.entity.aliases or []), full_name]
        session.add(projected.entity)
    edge_locators: list[dict[str, Any] | None] = list(locators) if locators else [None]
    for locator in edge_locators:
        record_edge(
            session,
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=document_id,
            downstream_kind=AssetKind.ENTITY,
            downstream_id=projected.entity.id,
            edge_type="produces",
            tenant_id=tenant_id,
            edge_metadata={"action": "extracted"},
            locator=locator,
            downstream_locator={"properties": ["canonical_name"]},
        )
    return projected.entity, projected.created


__all__ = [
    "persist_extracted_entities",
    "_project_extracted_entity",
]
