"""Relationship-predicate surface resolution against the governed relationship
type registry."""

from __future__ import annotations

import uuid

from sqlmodel import Session, col, select

from backend.models.knowledge.relationship_type_definitions import (
    ENTITY_TYPE_WILDCARD,
    RelationshipTypeDefinition,
)
from backend.modules.ontology.vocabulary_resolution.resolution_helpers import (
    _promote,
    _rank,
    _similarity,
    _tenant_scoped,
    normalize_surface,
)
from backend.modules.ontology.vocabulary_resolution.resolution_models import (
    KIND_RELATIONSHIP_TYPE,
    RELATIONSHIP_CONFIDENCE_THRESHOLD,
    ResolutionCandidate,
    ResolutionResult,
)
from backend.modules.ontology.vocabulary_resolution.type_embeddings import (
    EMBEDDING_MATCH_REASON,
    TypeEmbeddingContext,
    render_relationship_type_for_embedding,
)


def resolve_relationship_surface(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    raw_predicate: str,
    from_entity_type: str | None = None,
    to_entity_type: str | None = None,
    limit: int = 5,
    embedding: TypeEmbeddingContext | None = None,
) -> ResolutionResult:
    normalized = normalize_surface(raw_predicate)
    stmt = select(RelationshipTypeDefinition).where(
        col(RelationshipTypeDefinition.project_id) == project_id,
        col(RelationshipTypeDefinition.deprecated_at).is_(None),
    )
    stmt = _tenant_scoped(stmt, RelationshipTypeDefinition.tenant_id, tenant_id)
    candidates: list[ResolutionCandidate] = []
    eligible_rows: list[RelationshipTypeDefinition] = []
    for row in session.exec(stmt).all():
        endpoint_score = _endpoint_score(row, from_entity_type, to_entity_type)
        if endpoint_score < 0:
            continue
        eligible_rows.append(row)
        surfaces = [
            (row.name, "name"),
            *[(alias, "alias") for alias in (row.predicate_aliases or [])],
        ]
        best_score = 0.0
        best_reason = "similarity"
        for surface, reason in surfaces:
            candidate_norm = normalize_surface(str(surface))
            if normalized == candidate_norm:
                best_score = 1.0 if reason == "name" else 0.96
                best_reason = reason
                break
            similarity = _similarity(normalized, candidate_norm)
            if similarity > best_score:
                best_score = similarity
                best_reason = "similarity"
        best_score = min(1.0, best_score + endpoint_score)
        if best_score >= 0.5:
            candidates.append(
                ResolutionCandidate(
                    kind=KIND_RELATIONSHIP_TYPE,
                    name=row.name,
                    score=best_score,
                    match_reason=best_reason,
                    relationship_type=row.name,
                    from_entity_type=row.from_entity_type,
                    to_entity_type=row.to_entity_type,
                )
            )
    ranked = _rank(candidates, limit)
    winner = ranked[0] if ranked and ranked[0].score >= RELATIONSHIP_CONFIDENCE_THRESHOLD else None
    # Semantic fallback over the endpoint-eligible predicates only, so the
    # encoder never proposes a relationship its from/to types forbid.
    if winner is None and embedding is not None and eligible_rows:
        rows_by_name = {row.name: row for row in eligible_rows}
        rendered_by_name = {
            row.name: render_relationship_type_for_embedding(
                name=row.name,
                display_name=row.display_name,
                description=row.description,
                aliases=row.predicate_aliases,
                from_entity_type=row.from_entity_type,
                to_entity_type=row.to_entity_type,
            )
            for row in eligible_rows
        }
        match = embedding.best_match(
            raw_surface=raw_predicate,
            rendered_by_name=rendered_by_name,
            threshold=embedding.relationship_threshold,
        )
        if match is not None:
            name, cosine = match
            matched_row = rows_by_name[name]
            winner = ResolutionCandidate(
                kind=KIND_RELATIONSHIP_TYPE,
                name=name,
                score=cosine,
                match_reason=EMBEDDING_MATCH_REASON,
                relationship_type=name,
                from_entity_type=matched_row.from_entity_type,
                to_entity_type=matched_row.to_entity_type,
            )
            ranked = _promote(winner, ranked, limit)
    return ResolutionResult(
        kind=KIND_RELATIONSHIP_TYPE,
        raw_name=raw_predicate,
        normalized_name=normalized,
        resolved=winner is not None,
        confidence=winner.score if winner else (ranked[0].score if ranked else 0.0),
        candidates=ranked,
        canonical_relationship_type=winner.relationship_type if winner else None,
    )


def _endpoint_score(
    row: RelationshipTypeDefinition,
    from_entity_type: str | None,
    to_entity_type: str | None,
) -> float:
    """Endpoint-compatibility bonus, or -1.0 when a queried endpoint is
    incompatible.

    A wildcard ('*') QUERY endpoint is unconstrained -- symmetric with a
    wildcard DECLARED endpoint -- so it never hard-rejects a concrete
    definition.
    """

    score = 0.0
    if from_entity_type and from_entity_type != ENTITY_TYPE_WILDCARD:
        if row.from_entity_type == from_entity_type:
            score += 0.04
        elif row.from_entity_type == ENTITY_TYPE_WILDCARD:
            score += 0.01
        else:
            return -1.0
    if to_entity_type and to_entity_type != ENTITY_TYPE_WILDCARD:
        if row.to_entity_type == to_entity_type:
            score += 0.04
        elif row.to_entity_type == ENTITY_TYPE_WILDCARD:
            score += 0.01
        else:
            return -1.0
    return score
