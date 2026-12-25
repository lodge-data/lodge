"""Entity-type surface resolution against the governed type registry."""

from __future__ import annotations

import uuid

from sqlmodel import Session, col, select

from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.modules.ontology.vocabulary_resolution.resolution_helpers import (
    _promote,
    _rank,
    _similarity,
    _tenant_scoped,
    normalize_surface,
)
from backend.modules.ontology.vocabulary_resolution.resolution_models import (
    ENTITY_TYPE_CONFIDENCE_THRESHOLD,
    KIND_ENTITY_TYPE,
    ResolutionCandidate,
    ResolutionResult,
)
from backend.modules.ontology.vocabulary_resolution.type_embeddings import (
    EMBEDDING_MATCH_REASON,
    TypeEmbeddingContext,
    render_entity_type_for_embedding,
)


def resolve_entity_type_surface(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    raw_type: str,
    limit: int = 5,
    embedding: TypeEmbeddingContext | None = None,
) -> ResolutionResult:
    normalized = normalize_surface(raw_type)
    stmt = select(EntityTypeDefinition).where(col(EntityTypeDefinition.project_id) == project_id)
    stmt = _tenant_scoped(stmt, EntityTypeDefinition.tenant_id, tenant_id)
    stmt = stmt.where(col(EntityTypeDefinition.deprecated_at).is_(None))
    rows = list(session.exec(stmt).all())
    candidates: list[ResolutionCandidate] = []
    for row in rows:
        surfaces = [(row.name, "name"), *[(alias, "alias") for alias in (row.type_aliases or [])]]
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
        if best_score >= 0.5:
            candidates.append(
                ResolutionCandidate(
                    kind=KIND_ENTITY_TYPE,
                    name=row.name,
                    score=best_score,
                    match_reason=best_reason,
                    entity_type=row.name,
                )
            )
    ranked = _rank(candidates, limit)
    winner = ranked[0] if ranked and ranked[0].score >= ENTITY_TYPE_CONFIDENCE_THRESHOLD else None
    # Semantic fallback: when no surface (name/alias/character-similarity) clears
    # the gate, the encoder may still recognize the type ("firm" -> organization).
    if winner is None and embedding is not None:
        rendered_by_name = {
            row.name: render_entity_type_for_embedding(
                name=row.name,
                display_name=row.display_name,
                description=row.description,
                aliases=row.type_aliases,
            )
            for row in rows
        }
        match = embedding.best_match(
            raw_surface=raw_type,
            rendered_by_name=rendered_by_name,
            threshold=embedding.entity_threshold,
        )
        if match is not None:
            name, cosine = match
            winner = ResolutionCandidate(
                kind=KIND_ENTITY_TYPE,
                name=name,
                score=cosine,
                match_reason=EMBEDDING_MATCH_REASON,
                entity_type=name,
            )
            ranked = _promote(winner, ranked, limit)
    return ResolutionResult(
        kind=KIND_ENTITY_TYPE,
        raw_name=raw_type,
        normalized_name=normalized,
        resolved=winner is not None,
        confidence=winner.score if winner else (ranked[0].score if ranked else 0.0),
        candidates=ranked,
        canonical_entity_type=winner.entity_type if winner else None,
    )
