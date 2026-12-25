"""Result/schema types for multi-outcome adjudication import.

Split out of ``multi_outcome_import.py`` (move-only).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from backend.modules.ontology.identity_resolution.review_actions import (
    ReviewActionImportResult,
)
from backend.modules.ontology.identity_resolution.specialization_relationship_import import (
    RelationshipPlanImportResult,
)

MULTI_OUTCOME_IMPORT_SCHEMA = "lodge.identity_resolution.multi_outcome_import.v1"
IDENTITY_FINAL_OUTCOMES = {"same_entity", "distinct", "specialization_of", "insufficient_context"}
MUTATING_OUTCOMES = {"same_entity", "distinct", "specialization_of"}


@dataclass
class MultiOutcomeIdentityPlanResult:
    actions: list[dict[str, Any]]
    stats: dict[str, int]
    errors: list[dict[str, Any]] = field(default_factory=list)

    def to_json(self) -> dict[str, Any]:
        return {
            "schema": "lodge.identity_resolution.multi_outcome_identity_plan.v1",
            "created_at": datetime.now(UTC).isoformat(),
            "actions": self.actions,
            "stats": self.stats,
            "errors": self.errors,
            "verdict": "ready" if not self.errors else "fail",
        }


@dataclass
class MultiOutcomeImportResult:
    batch_id: str | None
    identity_plan: MultiOutcomeIdentityPlanResult
    identity_import: ReviewActionImportResult | None
    relationship_import: RelationshipPlanImportResult | None
    apply_identity: bool
    apply_relationships: bool
    accept_relationships: bool

    @property
    def errors(self) -> list[dict[str, Any]]:
        errors = list(self.identity_plan.errors)
        if self.identity_import is not None:
            errors.extend(self.identity_import.errors)
        if self.relationship_import is not None:
            errors.extend(self.relationship_import.errors)
        return errors

    @property
    def verdict(self) -> str:
        if self.errors:
            return "fail"
        if (self.identity_import is not None and self.identity_import.applied) or (
            self.relationship_import is not None and self.relationship_import.applied
        ):
            return "applied"
        return "dry_run_pass"

    def to_json(self) -> dict[str, Any]:
        return {
            "schema": MULTI_OUTCOME_IMPORT_SCHEMA,
            "created_at": datetime.now(UTC).isoformat(),
            "batch_id": self.batch_id,
            "apply_identity": self.apply_identity,
            "apply_relationships": self.apply_relationships,
            "accept_relationships": self.accept_relationships,
            "identity_plan": self.identity_plan.to_json(),
            "identity_import": (
                self.identity_import.to_json() if self.identity_import is not None else None
            ),
            "relationship_import": (
                self.relationship_import.to_json() if self.relationship_import is not None else None
            ),
            "errors": self.errors,
            "verdict": self.verdict,
        }
