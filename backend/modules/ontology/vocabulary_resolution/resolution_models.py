"""Shared kinds, thresholds, and result dataclasses for vocabulary resolution."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from backend.models.knowledge.ontology_resolution_observations import (
    RESOLUTION_RESOLVED,
    RESOLUTION_UNRESOLVED,
)

ResolutionKind = Literal[
    "entity_type", "entity_property", "relationship_type", "relationship_property"
]
KIND_ENTITY_TYPE: ResolutionKind = "entity_type"
KIND_ENTITY_PROPERTY: ResolutionKind = "entity_property"
KIND_RELATIONSHIP_TYPE: ResolutionKind = "relationship_type"
KIND_RELATIONSHIP_PROPERTY: ResolutionKind = "relationship_property"

FIELD_CONFIDENCE_THRESHOLD = 0.86
RELATIONSHIP_CONFIDENCE_THRESHOLD = 0.86
ENTITY_TYPE_CONFIDENCE_THRESHOLD = 0.9


@dataclass(frozen=True)
class ResolutionCandidate:
    """One registry candidate for a raw extraction surface."""

    kind: ResolutionKind
    name: str
    score: float
    match_reason: str
    entity_type: str | None = None
    property_name: str | None = None
    relationship_type: str | None = None
    from_entity_type: str | None = None
    to_entity_type: str | None = None
    value_type: str | None = None

    def to_summary(self) -> dict[str, Any]:
        return {
            key: value
            for key, value in {
                "kind": self.kind,
                "name": self.name,
                "score": round(self.score, 4),
                "match_reason": self.match_reason,
                "entity_type": self.entity_type,
                "property_name": self.property_name,
                "relationship_type": self.relationship_type,
                "from_entity_type": self.from_entity_type,
                "to_entity_type": self.to_entity_type,
                "value_type": self.value_type,
            }.items()
            if value is not None
        }


@dataclass(frozen=True)
class ResolutionResult:
    """Resolved target plus ranked candidates."""

    kind: ResolutionKind
    raw_name: str
    normalized_name: str
    resolved: bool
    confidence: float
    candidates: list[ResolutionCandidate]
    canonical_entity_type: str | None = None
    canonical_property_name: str | None = None
    canonical_relationship_type: str | None = None

    @property
    def status(self) -> str:
        return RESOLUTION_RESOLVED if self.resolved else RESOLUTION_UNRESOLVED
