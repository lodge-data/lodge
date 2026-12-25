"""Operator-readable counts for a mapping-scoped ontology purge."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class MappingPurgeStats:
    tabular_contributions: int = 0
    entity_contributions: int = 0
    relationship_contributions: int = 0
    relationship_bundles: int = 0
    property_provenance: int = 0
    time_series_refs: int = 0
    graph_fact_proposals: int = 0
    projection_runs: int = 0
    entity_profiles: int = 0
    resolution_decisions: int = 0
    merge_history: int = 0
    materializations: int = 0
    lineage_edges: int = 0
    relationships_deleted: int = 0
    entities_archived: int = 0

    def to_payload(self) -> dict[str, int]:
        return {
            "tabular_contributions": self.tabular_contributions,
            "entity_contributions": self.entity_contributions,
            "relationship_contributions": self.relationship_contributions,
            "relationship_bundles": self.relationship_bundles,
            "property_provenance": self.property_provenance,
            "time_series_refs": self.time_series_refs,
            "graph_fact_proposals": self.graph_fact_proposals,
            "projection_runs": self.projection_runs,
            "entity_profiles": self.entity_profiles,
            "resolution_decisions": self.resolution_decisions,
            "merge_history": self.merge_history,
            "materializations": self.materializations,
            "lineage_edges": self.lineage_edges,
            "relationships_deleted": self.relationships_deleted,
            "entities_archived": self.entities_archived,
        }
