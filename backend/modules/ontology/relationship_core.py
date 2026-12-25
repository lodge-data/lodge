"""Relationship core: predicate resolution, edge identity, conflicts.

Three deterministic primitives for governed relationship processing:

1. **Predicate resolution** — open-vocabulary surface predicates from
   extraction resolve into the governed ``RelationshipTypeDefinition``
   vocabulary via normalized names and operator-curated aliases.
   Unresolved predicates come back ``unmapped`` so callers route them to
   the proposal review queue instead of minting ungoverned edge types.
2. **Qualifier-aware edge identity** — a stable identity key that
   includes the type's discriminator qualifier values, so re-assertions
   of one fact converge while distinct episodes (different ``start``,
   different role) stay distinct edges.
3. **Conflict detection** — categorical conflicts between an incoming
   assertion and existing edges: a negation against an asserted edge
   with the same identity, and cardinality violations for one_to_one /
   one_to_many / many_to_one types.

The registry uses qualifier-aware identity when its caller supplies the
relationship type's discriminator fields.
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from dataclasses import dataclass
from typing import Any, Literal

from sqlmodel import Session, col, select

from backend.models.knowledge.relationship_type_definitions import (
    RelationshipTypeDefinition,
)

PredicateOutcome = Literal["resolved", "resolved_via_alias", "unmapped"]
ConflictKind = Literal["negation_conflict", "cardinality_conflict"]


def normalize_predicate(surface: str) -> str:
    """Lowercase snake_case normalization of a surface predicate."""

    cleaned = re.sub(r"[^a-z0-9]+", "_", surface.strip().lower())
    return cleaned.strip("_")


@dataclass(frozen=True)
class PredicateResolution:
    outcome: PredicateOutcome
    surface: str
    normalized: str
    type_name: str | None = None
    definition_id: uuid.UUID | None = None


def resolve_predicate(
    definitions: list[RelationshipTypeDefinition],
    surface: str,
) -> PredicateResolution:
    """Resolve a surface predicate against governed definitions.

    Exact normalized-name match wins over alias match; deprecated
    definitions never resolve. Ambiguous aliases (two active types
    claiming one alias) deliberately resolve to neither — that is a
    governance error the review queue should surface, not a coin flip.
    """

    normalized = normalize_predicate(surface)
    if not normalized:
        return PredicateResolution(outcome="unmapped", surface=surface, normalized="")
    active = [d for d in definitions if d.deprecated_at is None]
    for definition in active:
        if normalize_predicate(definition.name) == normalized:
            return PredicateResolution(
                outcome="resolved",
                surface=surface,
                normalized=normalized,
                type_name=definition.name,
                definition_id=definition.id,
            )
    alias_owners = [
        definition
        for definition in active
        if normalized
        in {normalize_predicate(alias) for alias in (definition.predicate_aliases or [])}
    ]
    if len(alias_owners) == 1:
        definition = alias_owners[0]
        return PredicateResolution(
            outcome="resolved_via_alias",
            surface=surface,
            normalized=normalized,
            type_name=definition.name,
            definition_id=definition.id,
        )
    return PredicateResolution(outcome="unmapped", surface=surface, normalized=normalized)


def project_relationship_definitions(
    session: Session,
    *,
    project_id: uuid.UUID,
) -> list[RelationshipTypeDefinition]:
    stmt = select(RelationshipTypeDefinition).where(
        col(RelationshipTypeDefinition.project_id) == project_id
    )
    return list(session.exec(stmt).all())


def relationship_identity_key(
    *,
    type_name: str,
    from_entity_id: uuid.UUID,
    to_entity_id: uuid.UUID,
    qualifiers: dict[str, Any] | None,
    qualifier_discriminators: list[str],
) -> str:
    """Stable edge identity including discriminator qualifier values.

    Non-discriminator qualifiers never affect identity, so enriching an
    edge with extra detail re-asserts the same edge. Missing
    discriminator values hash as null — an undated assertion converges
    with other undated assertions but stays distinct from dated ones.
    """

    payload = json.dumps(
        [
            type_name,
            str(from_entity_id),
            str(to_entity_id),
            {name: (qualifiers or {}).get(name) for name in qualifier_discriminators},
        ],
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class EdgeAssertion:
    """An incoming or existing edge in conflict-detection terms."""

    identity_key: str
    type_name: str
    from_entity_id: uuid.UUID
    to_entity_id: uuid.UUID
    polarity: str = "asserted"  # asserted | negated


@dataclass(frozen=True)
class EdgeConflict:
    kind: ConflictKind
    incoming_identity_key: str
    existing_identity_key: str
    detail: str


def detect_edge_conflicts(
    incoming: EdgeAssertion,
    existing: list[EdgeAssertion],
    *,
    cardinality: str,
) -> list[EdgeConflict]:
    """Categorical conflicts between an incoming assertion and the graph.

    - ``negation_conflict``: same identity asserted with opposite
      polarity.
    - ``cardinality_conflict``: a one_to_one / one_to_many / many_to_one
      type gaining a second distinct edge on a constrained endpoint.
    """

    conflicts: list[EdgeConflict] = []
    for edge in existing:
        if edge.type_name != incoming.type_name:
            continue
        if edge.identity_key == incoming.identity_key and edge.polarity != incoming.polarity:
            conflicts.append(
                EdgeConflict(
                    kind="negation_conflict",
                    incoming_identity_key=incoming.identity_key,
                    existing_identity_key=edge.identity_key,
                    detail=(
                        f"{incoming.polarity} assertion contradicts existing "
                        f"{edge.polarity} edge of the same identity"
                    ),
                )
            )
            continue
        if edge.identity_key == incoming.identity_key:
            continue  # same edge re-asserted: never a conflict
        from_constrained = cardinality in ("one_to_one", "many_to_one")
        to_constrained = cardinality in ("one_to_one", "one_to_many")
        if (
            from_constrained
            and edge.from_entity_id == incoming.from_entity_id
            and edge.to_entity_id != incoming.to_entity_id
        ) or (
            to_constrained
            and edge.to_entity_id == incoming.to_entity_id
            and edge.from_entity_id != incoming.from_entity_id
        ):
            conflicts.append(
                EdgeConflict(
                    kind="cardinality_conflict",
                    incoming_identity_key=incoming.identity_key,
                    existing_identity_key=edge.identity_key,
                    detail=(
                        f"cardinality {cardinality} forbids a second "
                        f"{incoming.type_name} edge on a constrained endpoint"
                    ),
                )
            )
    return conflicts


__all__ = [
    "EdgeAssertion",
    "EdgeConflict",
    "PredicateResolution",
    "detect_edge_conflicts",
    "normalize_predicate",
    "project_relationship_definitions",
    "relationship_identity_key",
    "resolve_predicate",
]
