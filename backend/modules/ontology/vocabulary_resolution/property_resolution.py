"""Property-surface resolution: inline type attachments plus the project-level
canonical property vocabulary ring."""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session, col, select

from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.modules.ontology.vocabulary_resolution.resolution_helpers import (
    _rank,
    _similarity,
    _tenant_scoped,
    _types_compatible,
    normalize_surface,
)
from backend.modules.ontology.vocabulary_resolution.resolution_models import (
    FIELD_CONFIDENCE_THRESHOLD,
    KIND_ENTITY_PROPERTY,
    KIND_RELATIONSHIP_PROPERTY,
    ResolutionCandidate,
    ResolutionKind,
    ResolutionResult,
)


def _value_type(raw_value: Any, declared: str | None = None) -> str:
    if declared:
        normalized = declared.lower()
        return "number" if normalized in {"int", "integer", "float", "numeric"} else normalized
    if isinstance(raw_value, bool):
        return "boolean"
    if isinstance(raw_value, (int, float)):
        return "number"
    if raw_value is None:
        return "unknown"
    return "string"


def _property_aliases(prop: dict[str, Any]) -> list[str]:
    aliases = prop.get("aliases")
    if not isinstance(aliases, list):
        return []
    return [str(alias) for alias in aliases if str(alias or "").strip()]


def resolve_relationship_property_surface(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    relationship_type: str,
    raw_field: str,
    raw_value: Any = None,
    value_type: str | None = None,
    limit: int = 5,
) -> ResolutionResult:
    """Relationship-qualifier twin of ``resolve_property_surface``: ring one is
    the relationship type's inline property attachments, ring two the
    project-level canonical property vocabulary."""

    stmt = select(RelationshipTypeDefinition).where(
        col(RelationshipTypeDefinition.project_id) == project_id,
        col(RelationshipTypeDefinition.name) == relationship_type,
    )
    stmt = _tenant_scoped(stmt, RelationshipTypeDefinition.tenant_id, tenant_id)
    type_row = session.exec(stmt).first()
    return _resolve_property_common(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        kind=KIND_RELATIONSHIP_PROPERTY,
        scope_name=relationship_type,
        inline_properties=(type_row.properties if type_row is not None else []) or [],
        raw_field=raw_field,
        raw_value=raw_value,
        value_type=value_type,
        limit=limit,
    )


def resolve_property_surface(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type: str,
    raw_field: str,
    raw_value: Any = None,
    value_type: str | None = None,
    limit: int = 5,
) -> ResolutionResult:
    stmt = select(EntityTypeDefinition).where(
        col(EntityTypeDefinition.project_id) == project_id,
        col(EntityTypeDefinition.name) == entity_type,
    )
    stmt = _tenant_scoped(stmt, EntityTypeDefinition.tenant_id, tenant_id)
    type_row = session.exec(stmt).first()
    return _resolve_property_common(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        kind=KIND_ENTITY_PROPERTY,
        scope_name=entity_type,
        inline_properties=(type_row.properties if type_row is not None else []) or [],
        raw_field=raw_field,
        raw_value=raw_value,
        value_type=value_type,
        limit=limit,
    )


def _best_property_surface_score(
    normalized: str,
    surfaces: list[tuple[str, str]],
    *,
    exact_name_score: float,
    exact_alias_score: float,
    similarity_penalty: float,
    reason_prefix: str,
) -> tuple[float, str]:
    """One scoring pass over a property's (surface, reason) candidates."""
    best_score = 0.0
    best_reason = f"{reason_prefix}similarity"
    for surface, reason in surfaces:
        candidate_norm = normalize_surface(surface)
        if normalized == candidate_norm:
            return (
                exact_name_score if reason == "name" else exact_alias_score,
                f"{reason_prefix}{reason}",
            )
        adjusted = max(0.0, _similarity(normalized, candidate_norm) - similarity_penalty)
        if adjusted > best_score:
            best_score = adjusted
    return best_score, best_reason


def _type_compat_adjust(
    score: float, reason: str, expected_value_type: str, declared_type: str
) -> tuple[float, str]:
    if _types_compatible(expected_value_type, declared_type):
        return min(1.0, score + 0.04), reason
    if score < 1.0:
        return max(0.0, score - 0.12), f"{reason}_type_mismatch"
    return score, reason


def _resolve_property_common(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    kind: ResolutionKind,
    scope_name: str,
    inline_properties: list[Any],
    raw_field: str,
    raw_value: Any,
    value_type: str | None,
    limit: int,
) -> ResolutionResult:
    normalized = normalize_surface(raw_field)
    expected_value_type = _value_type(raw_value, value_type)
    candidates: list[ResolutionCandidate] = []
    for prop in inline_properties:
        if not isinstance(prop, dict) or not isinstance(prop.get("name"), str):
            continue
        prop_name = str(prop["name"])
        declared_type = str(prop.get("type") or "string")
        surfaces = [(prop_name, "name"), *[(alias, "alias") for alias in _property_aliases(prop)]]
        best_score, best_reason = _best_property_surface_score(
            normalized,
            surfaces,
            exact_name_score=1.0,
            exact_alias_score=0.96,
            similarity_penalty=0.0,
            reason_prefix="",
        )
        best_score, best_reason = _type_compat_adjust(
            best_score, best_reason, expected_value_type, declared_type
        )
        if best_score >= 0.5:
            candidates.append(
                ResolutionCandidate(
                    kind=kind,
                    name=f"{scope_name}.{prop_name}",
                    score=best_score,
                    match_reason=best_reason,
                    entity_type=scope_name,
                    property_name=prop_name,
                    value_type=declared_type,
                )
            )
    # Second ring: the PROJECT-LEVEL canonical property vocabulary, at a small
    # penalty below the type's own attachments. This is what lets "state" bind
    # on a type that has not attached it yet (cross-entity-set filtering).
    from backend.models.knowledge.ontology_property_definitions import (
        OntologyPropertyDefinition,
    )

    attached_names = {c.property_name for c in candidates}
    defs_stmt = select(OntologyPropertyDefinition).where(
        col(OntologyPropertyDefinition.project_id) == project_id,
        col(OntologyPropertyDefinition.deprecated_at).is_(None),
    )
    defs_stmt = _tenant_scoped(defs_stmt, OntologyPropertyDefinition.tenant_id, tenant_id)
    for definition in session.exec(defs_stmt).all():
        if definition.name in attached_names:
            continue
        surfaces = [
            (str(definition.name), "name"),
            *[(str(alias), "alias") for alias in (definition.aliases or [])],
        ]
        # Ring penalty keeps type-attached properties ahead on ties.
        best_score, best_reason = _best_property_surface_score(
            normalized,
            surfaces,
            exact_name_score=0.96,
            exact_alias_score=0.92,
            similarity_penalty=0.04,
            reason_prefix="canonical_",
        )
        best_score, best_reason = _type_compat_adjust(
            best_score, best_reason, expected_value_type, definition.value_type
        )
        if best_score >= 0.5:
            candidates.append(
                ResolutionCandidate(
                    kind=kind,
                    name=f"*.{definition.name}",
                    score=best_score,
                    match_reason=best_reason,
                    entity_type=scope_name,
                    property_name=definition.name,
                    value_type=definition.value_type,
                )
            )
    ranked = _rank(candidates, limit)
    winner = ranked[0] if ranked and ranked[0].score >= FIELD_CONFIDENCE_THRESHOLD else None
    return ResolutionResult(
        kind=kind,
        raw_name=raw_field,
        normalized_name=normalized,
        resolved=winner is not None,
        confidence=winner.score if winner else (ranked[0].score if ranked else 0.0),
        candidates=ranked,
        canonical_entity_type=scope_name if winner else None,
        canonical_property_name=winner.property_name if winner else None,
    )
