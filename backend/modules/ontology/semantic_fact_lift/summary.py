"""Summary and timing metadata for semantic fact-lift projection."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from time import perf_counter
from typing import Any


@dataclass(frozen=True)
class LiftCandidate:
    fact_id: uuid.UUID
    from_entity_id: uuid.UUID
    to_entity_id: uuid.UUID
    relationship_type: str
    edge_properties: dict[str, Any]
    relationship_properties: dict[str, Any]
    contribution_key: str
    evidence_locator: dict[str, Any] | None
    evidence_summary: str | None


@dataclass
class SemanticFactLiftProjectionSummary:
    relationships: int = 0
    chunks: int = 0
    candidates: int = 0
    active_keys: int = 0
    created_relationships: int = 0
    updated_relationships: int = 0
    inserted_contributions: int = 0
    updated_contributions: int = 0
    skipped_missing_role: int = 0
    skipped_missing_endpoint: int = 0
    skipped_self_relationship: int = 0
    stale_relationship_contribution_count: int = 0
    stale_relationship_edge_count: int = 0
    scopes_cleaned: int = 0
    stage_timings_sec: dict[str, float] = field(default_factory=dict)

    def as_metadata(self) -> dict[str, Any]:
        return {
            "relationships": self.relationships,
            "chunks": self.chunks,
            "candidates": self.candidates,
            "active_keys": self.active_keys,
            "created_relationships": self.created_relationships,
            "updated_relationships": self.updated_relationships,
            "inserted_contributions": self.inserted_contributions,
            "updated_contributions": self.updated_contributions,
            "skipped_missing_role": self.skipped_missing_role,
            "skipped_missing_endpoint": self.skipped_missing_endpoint,
            "skipped_self_relationship": self.skipped_self_relationship,
            "stale_relationship_contribution_count": (
                self.stale_relationship_contribution_count
            ),
            "stale_relationship_edge_count": self.stale_relationship_edge_count,
            "scopes_cleaned": self.scopes_cleaned,
            "stage_timings_sec": dict(self.stage_timings_sec),
        }


def add_stage_timing(
    summary: SemanticFactLiftProjectionSummary,
    stage_name: str,
    started_at: float,
) -> None:
    summary.stage_timings_sec[stage_name] = round(
        summary.stage_timings_sec.get(stage_name, 0.0) + perf_counter() - started_at,
        6,
    )


__all__ = ["LiftCandidate", "SemanticFactLiftProjectionSummary", "add_stage_timing"]
