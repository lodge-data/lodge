"""Contracts and constants for inferred relationship projection."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_profiles import EntityProfile
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition

INFERRED_RELATIONSHIP_PROJECTOR_STAGE = "inferred_relationship_projection"
INFERRED_RELATIONSHIP_PROJECTOR_KEY = "inferred_relationship_proposer"
MAX_RATIONALE_CHARS = 1200
MAX_EVIDENCE_CHARS = 2000
MAX_PROMPT_CONTEXT_CHARS = 14000
DEFAULT_PROFILE_PROPERTY_LIMIT = 12
PROPOSAL_TITLE_MAX_LENGTH = 256


class RelationshipInferenceUnavailable(RuntimeError):
    """Raised when no model adapter can execute inference."""


class InvalidRelationshipInferenceOutput(ValueError):
    """Raised when model output does not match the expected schema."""


@dataclass(frozen=True)
class RelationshipInferenceCandidate:
    """One bounded candidate pair sent to the model/agent adapter."""

    relationship_type: RelationshipTypeDefinition
    policy: Mapping[str, Any]
    from_entity: Entity
    to_entity: Entity
    from_profile: EntityProfile
    to_profile: EntityProfile
    evidence_summary: str
    evidence_locator: dict[str, Any]
    proposal_key: str


@dataclass(frozen=True)
class RelationshipInferenceResult:
    """Validated result from a model-backed relationship inference call."""

    relationship_exists: bool
    confidence: float
    rationale: str
    evidence_summary: str | None = None
    properties: dict[str, Any] = field(default_factory=dict)


class RelationshipInferenceAdapter(Protocol):
    """Model adapter boundary for inference tests and production calls."""

    def infer_relationship(
        self,
        candidate: RelationshipInferenceCandidate,
    ) -> RelationshipInferenceResult | None:
        """Return an inference result or None when the model abstains."""


@dataclass(frozen=True)
class InferredRelationshipProjectionSummary:
    """Stage accounting for inferred relationship projection."""

    enabled_relationship_types: int = 0
    candidate_pairs_considered: int = 0
    candidate_pairs_blocked: int = 0
    candidate_pairs_sent: int = 0
    model_calls: int = 0
    model_failures: int = 0
    proposals_created: int = 0
    proposals_refreshed: int = 0
    proposals_suppressed: int = 0
    auto_accepted: int = 0
    needs_review: int = 0
    below_threshold: int = 0
    skipped_reason: str | None = None
    error_samples: tuple[str, ...] = ()

    @property
    def has_enabled_projectors(self) -> bool:
        return self.enabled_relationship_types > 0

    @property
    def stage_status(self) -> str:
        if not self.has_enabled_projectors or self.skipped_reason:
            return "skipped"
        return "completed"

    def stage_details(self) -> dict[str, Any]:
        details: dict[str, Any] = {
            "enabled_relationship_types": self.enabled_relationship_types,
            "candidate_pairs_considered": self.candidate_pairs_considered,
            "candidate_pairs_blocked": self.candidate_pairs_blocked,
            "candidate_pairs_sent": self.candidate_pairs_sent,
            "model_calls": self.model_calls,
            "model_failures": self.model_failures,
            "proposals_created": self.proposals_created,
            "proposals_refreshed": self.proposals_refreshed,
            "proposals_suppressed": self.proposals_suppressed,
            "auto_accepted": self.auto_accepted,
            "needs_review": self.needs_review,
            "below_threshold": self.below_threshold,
        }
        if self.skipped_reason:
            details["reason"] = self.skipped_reason
        if self.error_samples:
            details["error_samples"] = list(self.error_samples)
        return details


__all__ = [
    "DEFAULT_PROFILE_PROPERTY_LIMIT",
    "INFERRED_RELATIONSHIP_PROJECTOR_KEY",
    "INFERRED_RELATIONSHIP_PROJECTOR_STAGE",
    "InferredRelationshipProjectionSummary",
    "InvalidRelationshipInferenceOutput",
    "MAX_EVIDENCE_CHARS",
    "MAX_PROMPT_CONTEXT_CHARS",
    "MAX_RATIONALE_CHARS",
    "PROPOSAL_TITLE_MAX_LENGTH",
    "RelationshipInferenceAdapter",
    "RelationshipInferenceCandidate",
    "RelationshipInferenceResult",
    "RelationshipInferenceUnavailable",
]
