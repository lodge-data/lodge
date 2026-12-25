"""Result types shared by entity-resolution batch repair operations."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from backend.models.knowledge.entity_resolution_decisions import (
    EntityResolutionDecision,
)
from backend.models.knowledge.identity_resolution import EntityGraphRevision


@dataclass(frozen=True)
class BatchRepairResult:
    revision_id: uuid.UUID
    revision_number: int
    repaired_decision_count: int
    retained_decision_count: int


@dataclass(frozen=True)
class BatchRestoreResult:
    revision_id: uuid.UUID
    revision_number: int
    restored_decision_count: int
    retained_decision_count: int


@dataclass(frozen=True)
class BatchAdjudicationResult:
    revision_id: uuid.UUID
    revision_number: int
    accepted_decision_count: int
    rejected_decision_count: int
    retained_decision_count: int
    blocked_decision_ids: tuple[uuid.UUID, ...]


@dataclass(frozen=True)
class DecisionSetMutation:
    decisions: list[EntityResolutionDecision]
    revision: EntityGraphRevision
    retained_decision_count: int


__all__ = [
    "BatchAdjudicationResult",
    "BatchRepairResult",
    "BatchRestoreResult",
    "DecisionSetMutation",
]
