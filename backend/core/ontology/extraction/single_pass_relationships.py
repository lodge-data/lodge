"""Single-pass extractor: persist extracted relations as polarity-tagged
contributions and derive edges from net polarity.

Split out of ``single_pass.py``; see that module for the extractor overview.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any, Literal

from sqlmodel import Session, col, select

from backend.core.ontology.extraction.single_pass_citations import EvidenceLocator
from backend.core.ontology.extraction.single_pass_shared import (
    SINGLE_PASS_EXTRACTOR_KIND,
    _BoundEntity,
)
from backend.core.ontology.provenance.contributions import (
    record_relationship_document_contribution,
)
from backend.core.ontology.registry.relationships import create_relationship
from backend.models.knowledge.entities import EntityRelationship
from backend.modules.assets import AssetKind
from backend.modules.ontology.foundry.records import DocumentExtraction
from backend.modules.ontology.projection.contract import (
    REVIEW_STATUS_PROPOSED,
    ProjectionEnvelope,
)
from backend.modules.ontology.relationship_contributions.service import (
    upsert_relationship_contribution,
)
from backend.modules.ontology.vocabulary_resolution import resolve_relationship_surface
from backend.modules.ontology.vocabulary_resolution.type_embeddings import TypeEmbeddingContext

RELATION_DROP_ENDPOINT_UNBOUND = "endpoint_unbound"
RELATION_DROP_PREDICATE_UNRESOLVED = "predicate_unresolved"
RELATION_DROP_SELF_LOOP = "self_loop"
RELATION_DROP_OUT_OF_SCOPE = "relationship_type_out_of_scope"

#: One polarity-tagged assertion of a triple: (polarity, evidence text, evidence
#: locator or None when the evidence could not be cited to a chunk/page).
RelationItem = tuple[str, str, dict[str, Any] | None]


@dataclass
class DocumentRelationshipResult:
    """Outcome of persisting one document's extracted relations.

    ``dropped_relations`` carries every relation that failed binding, verbatim
    plus the failure reason, so the caller can PARK it as a raw observation:
    dropped relations are pipeline data (re-bindable after a vocabulary or
    alias fix without a new extraction), never silent counter decrements.
    The per-reason counts are derived from it so the funnel can never desync
    from the parked payloads.
    """

    edges_created: int = 0
    edges_flagged_review: int = 0
    denials_recorded: int = 0
    dropped_relations: list[dict[str, Any]] = field(default_factory=list)

    def _dropped(self, reason: str) -> int:
        return sum(1 for item in self.dropped_relations if item.get("reason") == reason)

    @property
    def relations_skipped_unbound(self) -> int:
        return self._dropped(RELATION_DROP_ENDPOINT_UNBOUND)

    @property
    def relations_unresolved(self) -> int:
        return self._dropped(RELATION_DROP_PREDICATE_UNRESOLVED)

    @property
    def relations_out_of_scope(self) -> int:
        return self._dropped(RELATION_DROP_OUT_OF_SCOPE)

    @property
    def relations_rejected_self_loop(self) -> int:
        return self._dropped(RELATION_DROP_SELF_LOOP)


def _find_existing_edge(
    session: Session,
    *,
    project_id: uuid.UUID,
    from_entity_id: uuid.UUID,
    to_entity_id: uuid.UUID,
    relationship_type: str,
) -> EntityRelationship | None:
    return session.exec(
        select(EntityRelationship).where(
            col(EntityRelationship.project_id) == project_id,
            col(EntityRelationship.from_entity_id) == from_entity_id,
            col(EntityRelationship.to_entity_id) == to_entity_id,
            col(EntityRelationship.relationship_type) == relationship_type,
        )
    ).first()


def _dropped_relation_payload(
    relation: Any,
    *,
    reason: str,
    subject: "_BoundEntity | None",
    obj: "_BoundEntity | None",
    evidence_locator: dict[str, Any] | None = None,
    resolved_relationship_type: str | None = None,
) -> dict[str, Any]:
    """The verbatim relation plus binding context, parked for re-binding."""
    return {
        "evidence_locator": evidence_locator,
        "resolved_relationship_type": resolved_relationship_type,
        "reason": reason,
        "predicate": str(relation.predicate),
        "subject_record_id": str(relation.subject_record_id),
        "object_record_id": str(relation.object_record_id),
        "subject_entity_id": str(subject.entity.id) if subject is not None else None,
        "subject_entity_type": subject.entity_type if subject is not None else None,
        "object_entity_id": str(obj.entity.id) if obj is not None else None,
        "object_entity_type": obj.entity_type if obj is not None else None,
        "polarity": str(relation.polarity),
        "evidence_context": str(relation.evidence_context or ""),
    }


def _stamp_edge_valid_time(
    session: Session,
    *,
    edge: EntityRelationship,
    qualifiers: dict[str, str],
) -> None:
    """Parse ``valid_from``/``valid_to`` qualifiers into the edge's interval.

    Extraction input is noisy prose, so this is deliberately fail-soft
    (unlike tabular mapping, which fails loudly): an unparseable or
    inverted window stamps nothing, and the raw qualifier still lands in
    edge properties plus the raw-observation triage queue, so nothing is
    lost. Each stated side is applied individually - "since 2015" must not
    clear an existing upper bound.
    """
    # Deferred import: backend.core must not import backend.modules at
    # module import time.
    from backend.modules.ontology.tabular_mapping.common import MappingValidationError
    from backend.modules.ontology.tabular_mapping.valid_time import parse_valid_time_cell

    changed = False
    bounds = {"valid_from": edge.valid_from, "valid_to": edge.valid_to}
    sides: tuple[tuple[str, Literal["from", "to"]], ...] = (
        ("valid_from", "from"),
        ("valid_to", "to"),
    )
    for key, edge_name in sides:
        raw = qualifiers.get(key)
        if raw is None or not str(raw).strip():
            continue
        try:
            parsed = parse_valid_time_cell(str(raw), edge=edge_name, label=key)
        except MappingValidationError:
            continue
        if parsed is not None and bounds[key] != parsed:
            bounds[key] = parsed
            changed = True
    if not changed:
        return
    if (
        bounds["valid_from"] is not None
        and bounds["valid_to"] is not None
        and bounds["valid_from"] > bounds["valid_to"]
    ):
        return
    edge.valid_from = bounds["valid_from"]
    edge.valid_to = bounds["valid_to"]
    # The raw qualifier strings also land in edge.properties via the normal
    # fill-gaps merge, which keeps the FIRST document's value. The columns
    # re-stamp on a later correcting document, so overwrite the display-model
    # copies too or the profile would show 2019 while queries say 2020.
    properties = dict(edge.properties or {})
    for key in ("valid_from", "valid_to"):
        bound = bounds[key]
        if bound is not None:
            properties[key] = bound.isoformat()
    edge.properties = properties
    session.add(edge)


def _bind_edge_qualifiers(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    document_id: uuid.UUID,
    edge: EntityRelationship,
    relationship_type: str,
    qualifiers: dict[str, str],
    extraction: DocumentExtraction,
    projection_envelope: ProjectionEnvelope,
) -> None:
    """Relation qualifiers (time spans, roles, amounts) become typed edge
    properties. Resolved keys merge into ``edge.properties`` (fill-gaps, the
    display model) and sync the typed filter index; every raw qualifier is
    recorded as a ``relationship_property`` observation so unresolved keys
    have a triage queue exactly like entity properties."""

    if not qualifiers:
        return
    # Deferred import: backend.core must not import backend.modules at module
    # import time.
    from backend.modules.ontology.operations.object_state import ensure_branch_relationship

    # One copy for the whole qualifier bind. Both the valid-time stamp and the
    # property merge below re-write an already-persisted edge, and taking the
    # copy once here keeps a single extraction from producing two working
    # copies of the same edge.
    edge = ensure_branch_relationship(session, edge)
    _stamp_edge_valid_time(session, edge=edge, qualifiers=qualifiers)
    from backend.modules.ontology.property_values.service import (
        sync_relationship_property_values,
    )
    from backend.modules.ontology.vocabulary_resolution import (
        KIND_RELATIONSHIP_PROPERTY,
        resolve_relationship_property_surface,
    )
    from backend.modules.ontology.vocabulary_resolution.storage import (
        RawObservationInput,
        record_raw_observation,
    )

    merged = dict(edge.properties or {})
    changed = False
    for raw_key, raw_value in qualifiers.items():
        resolution = resolve_relationship_property_surface(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            relationship_type=relationship_type,
            raw_field=raw_key,
            raw_value=raw_value,
        )
        record_raw_observation(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            observation=RawObservationInput(
                observation_kind=KIND_RELATIONSHIP_PROPERTY,
                # Bound: raw_name is VARCHAR(512) and keys are unbounded LLM
                # output; the full key survives in raw_value.
                raw_name=raw_key[:512],
                raw_value={"value": raw_value, "raw_key": raw_key},
                context="",
                entity_type_name=relationship_type,
                source_asset_kind=AssetKind.DOCUMENT,
                source_asset_id=document_id,
                projection_run_id=projection_envelope.run_id,
                extractor={
                    "kind": SINGLE_PASS_EXTRACTOR_KIND,
                    "model": str(extraction.extractor.get("model", "")),
                    "relationship_id": str(edge.id),
                },
            ),
            resolution=resolution,
        )
        target_key = (
            resolution.canonical_property_name
            if resolution.resolved and resolution.canonical_property_name
            # Fields ALWAYS attach: unresolved keys land verbatim in the JSONB
            # display model; only canonical keys get typed rows.
            else raw_key
        )
        if not merged.get(target_key):
            merged[target_key] = raw_value
            changed = True
    if changed:
        edge.properties = merged
        session.add(edge)
        session.flush()
        sync_relationship_property_values(session, edge)


def persist_extracted_relationships(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    document_id: uuid.UUID,
    extraction: DocumentExtraction,
    bound_by_record_id: dict[str, _BoundEntity],
    projection_envelope: ProjectionEnvelope,
    embedding: TypeEmbeddingContext | None,
    evidence_locator: EvidenceLocator | None = None,
    allowed_relationship_types: frozenset[str] = frozenset(),
) -> DocumentRelationshipResult:
    """Persist extracted relations as polarity-tagged contributions and derive
    edges from net polarity. Denials are NEVER edges: a relation asserted to hold
    creates/keeps the edge; a relation asserted NOT to hold is recorded as an
    edge-less negative fact; a triple that is both asserted and denied (within
    this document, or denied here while a prior source asserted it) keeps the edge
    but flags it for Fact Review.

    When ``allowed_relationship_types`` is non-empty (the source contract's
    scope), a relation that resolves to a type outside it is dropped with
    reason ``relationship_type_out_of_scope`` so the caller parks it.
    ``evidence_locator`` cites each relation's evidence to its chunk and page.
    """

    result = DocumentRelationshipResult()
    # Resolve each relation's predicate to a defined type and group the survivors
    # by (from_entity, to_entity, relationship_type) so net polarity is decided
    # per triple, not per mention.
    groups: dict[tuple[uuid.UUID, uuid.UUID, str], list[RelationItem]] = {}
    qualifiers_by_key: dict[tuple[uuid.UUID, uuid.UUID, str], dict[str, str]] = {}
    for relation in extraction.relations:
        evidence = str(relation.evidence_context or "")
        locator = evidence_locator.locate(evidence) if evidence_locator is not None else None
        subject = bound_by_record_id.get(relation.subject_record_id)
        obj = bound_by_record_id.get(relation.object_record_id)
        if subject is None or obj is None:
            result.dropped_relations.append(
                _dropped_relation_payload(
                    relation,
                    reason=RELATION_DROP_ENDPOINT_UNBOUND,
                    subject=subject,
                    obj=obj,
                    evidence_locator=locator,
                )
            )
            continue
        if subject.entity.archived_at is not None or obj.entity.archived_at is not None:
            result.dropped_relations.append(
                _dropped_relation_payload(
                    relation,
                    reason=RELATION_DROP_ENDPOINT_UNBOUND,
                    subject=subject,
                    obj=obj,
                    evidence_locator=locator,
                )
            )
            continue
        if subject.entity.id == obj.entity.id:
            # Two record ids that bind to one canonical entity carry no graph
            # information, and a canonical self-loop blocks revision activation.
            result.dropped_relations.append(
                _dropped_relation_payload(
                    relation,
                    reason=RELATION_DROP_SELF_LOOP,
                    subject=subject,
                    obj=obj,
                    evidence_locator=locator,
                )
            )
            continue
        resolution = resolve_relationship_surface(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            raw_predicate=relation.predicate,
            from_entity_type=subject.entity_type,
            to_entity_type=obj.entity_type,
            embedding=embedding,
        )
        if not resolution.resolved or resolution.canonical_relationship_type is None:
            result.dropped_relations.append(
                _dropped_relation_payload(
                    relation,
                    reason=RELATION_DROP_PREDICATE_UNRESOLVED,
                    subject=subject,
                    obj=obj,
                    evidence_locator=locator,
                )
            )
            continue
        canonical_type = resolution.canonical_relationship_type
        if allowed_relationship_types and canonical_type.lower() not in allowed_relationship_types:
            result.dropped_relations.append(
                _dropped_relation_payload(
                    relation,
                    reason=RELATION_DROP_OUT_OF_SCOPE,
                    subject=subject,
                    obj=obj,
                    evidence_locator=locator,
                    resolved_relationship_type=canonical_type,
                )
            )
            continue
        key = (subject.entity.id, obj.entity.id, canonical_type)
        groups.setdefault(key, []).append((str(relation.polarity), evidence, locator))
        for qualifier_key, qualifier_value in (relation.qualifiers or {}).items():
            if str(qualifier_key).strip() and str(qualifier_value).strip():
                qualifiers_by_key.setdefault(key, {}).setdefault(
                    str(qualifier_key).strip(), str(qualifier_value)
                )

    for (from_id, to_id, rel_type), items in groups.items():
        edge, created, flagged, denied = project_relation_group(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            document_id=document_id,
            from_entity_id=from_id,
            to_entity_id=to_id,
            relationship_type=rel_type,
            items=items,
            projection_envelope=projection_envelope,
        )
        result.edges_created += created
        result.edges_flagged_review += flagged
        result.denials_recorded += denied
        if edge is not None:
            _bind_edge_qualifiers(
                session,
                tenant_id=tenant_id,
                project_id=project_id,
                document_id=document_id,
                edge=edge,
                relationship_type=rel_type,
                qualifiers=qualifiers_by_key.get((from_id, to_id, rel_type)) or {},
                extraction=extraction,
                projection_envelope=projection_envelope,
            )
    return result


def project_relation_group(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    document_id: uuid.UUID,
    from_entity_id: uuid.UUID,
    to_entity_id: uuid.UUID,
    relationship_type: str,
    items: list[RelationItem],
    projection_envelope: ProjectionEnvelope,
) -> tuple[EntityRelationship | None, int, int, int]:
    """Project one (from, to, type) triple's polarity items into the graph.

    THE single place for net-polarity semantics: asserted creates/keeps the
    edge, denial alone records an edge-less negative fact, assert+deny (or a
    denial against a pre-existing edge) flags Fact Review. Shared by live
    extraction AND the rebind sweep - both write the same contribution keys
    (``single-pass:{from}:{to}:{type}:{polarity}``) and document attribution,
    so re-extraction after a sweep upserts instead of duplicating.

    Returns ``(edge, edges_created, edges_flagged, denials_recorded)``.
    """

    # The extraction loop already drops self-loops; this guard covers the
    # rebind sweep, which calls this function directly.
    if from_entity_id == to_entity_id:
        return None, 0, 0, 0

    has_asserted = any(item[0] == "asserted" for item in items)
    has_negated = any(item[0] == "negated" for item in items)
    existing_edge = _find_existing_edge(
        session,
        project_id=project_id,
        from_entity_id=from_entity_id,
        to_entity_id=to_entity_id,
        relationship_type=relationship_type,
    )
    # Conflict: asserted and denied together, or denied here while an edge
    # already exists from a prior asserting source.
    conflict = (has_asserted and has_negated) or (has_negated and existing_edge is not None)
    edge = existing_edge
    created = 0
    flagged = 0
    denied = 0
    if edge is None and has_asserted:
        edge = create_relationship(
            session,
            project_id,
            from_entity_id,
            to_entity_id,
            relationship_type,
            projection_envelope=projection_envelope,
        )
        created = 1
    if conflict and edge is not None and edge.review_status != REVIEW_STATUS_PROPOSED:
        edge.review_status = REVIEW_STATUS_PROPOSED
        session.add(edge)
        flagged = 1
    if edge is None and has_negated:
        denied = 1
    if edge is not None:
        # This document contributed to the edge (created it OR re-asserted /
        # denied an existing one): attribute it so re-extraction cleanup can
        # remove the edge when this was its only contributing document.
        record_relationship_document_contribution(
            session,
            project_id=project_id,
            document_id=document_id,
            relationship_id=edge.id,
            tenant_id=tenant_id,
            projection_envelope=projection_envelope,
        )
    # Every contribution carries its polarity; it links to the edge when one
    # exists (so denials sit on the edge for review) and is edge-less for a
    # pure denial. Polarity is in the key so asserted/negated coexist.
    for polarity, evidence, locator in items:
        upsert_relationship_contribution(
            session,
            project_id=project_id,
            relationship=edge,
            contribution_key=(
                f"single-pass:{from_entity_id}:{to_entity_id}:{relationship_type}:{polarity}"
            ),
            relationship_type=relationship_type,
            from_entity_id=from_entity_id,
            to_entity_id=to_entity_id,
            evidence_summary=(evidence[:2000] or None),
            evidence_locator=locator,
            projection_envelope=projection_envelope,
            polarity=polarity,
        )
    return edge, created, flagged, denied


__all__ = [
    "RELATION_DROP_ENDPOINT_UNBOUND",
    "RELATION_DROP_OUT_OF_SCOPE",
    "RELATION_DROP_PREDICATE_UNRESOLVED",
    "RELATION_DROP_SELF_LOOP",
    "DocumentRelationshipResult",
    "RelationItem",
    "persist_extracted_relationships",
    "project_relation_group",
]
