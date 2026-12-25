"""Result types for stale materialization cleanup."""

from __future__ import annotations

import uuid
from dataclasses import dataclass


@dataclass
class StaleCleanupSummary:
    stale_entity_key_count: int
    stale_orphan_entity_count: int
    stale_type_mismatched_entity_count: int
    stale_relationship_contribution_count: int
    stale_relationship_edge_count: int
    predecessor_mapping_ids: list[uuid.UUID]
    predecessor_relationship_mapping_ids: list[uuid.UUID]
    stage_timings_sec: dict[str, float]
