"""Payload accounting for connector ontology purges."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ConnectorOntologyPurgeStats:
    document_contributions: int = 0
    tabular_contributions: int = 0
    entity_contributions: int = 0
    relationship_contributions: int = 0
    property_provenance: int = 0
    entity_profiles: int = 0
    graph_fact_proposals: int = 0
    projection_runs: int = 0
    resolution_decisions: int = 0
    merge_history: int = 0
    tabular_profiles: int = 0
    tabular_proposals: int = 0
    tabular_mappings: int = 0
    tabular_materialization_runs: int = 0
    time_series_refs: int = 0
    materializations: int = 0
    lineage_edges: int = 0
    relationships_deleted: int = 0
    entities_archived: int = 0
    entity_vector_ids: tuple[str, ...] = ()

    def to_payload(self, *, dry_run: bool) -> dict[str, int]:
        deleted_document_contributions = 0 if dry_run else self.document_contributions
        deleted_tabular_contributions = 0 if dry_run else self.tabular_contributions
        return {
            "ontology_document_contributions_deleted": deleted_document_contributions,
            "ontology_tabular_contributions_deleted": deleted_tabular_contributions,
            "ontology_entity_contributions_deleted": 0 if dry_run else self.entity_contributions,
            "ontology_relationship_contributions_deleted": (
                0 if dry_run else self.relationship_contributions
            ),
            "ontology_property_provenance_deleted": 0 if dry_run else self.property_provenance,
            "ontology_entity_profiles_deleted": 0 if dry_run else self.entity_profiles,
            "ontology_graph_fact_proposals_deleted": 0 if dry_run else self.graph_fact_proposals,
            "ontology_projection_runs_deleted": 0 if dry_run else self.projection_runs,
            "ontology_resolution_decisions_deleted": 0 if dry_run else self.resolution_decisions,
            "ontology_merge_history_deleted": 0 if dry_run else self.merge_history,
            "ontology_profiles_deleted": 0 if dry_run else self.tabular_profiles,
            "ontology_proposals_deleted": 0 if dry_run else self.tabular_proposals,
            "ontology_mappings_deleted": 0 if dry_run else self.tabular_mappings,
            "ontology_materialization_runs_deleted": (
                0 if dry_run else self.tabular_materialization_runs
            ),
            "ontology_time_series_refs_deleted": 0 if dry_run else self.time_series_refs,
            "ontology_materializations_deleted": 0 if dry_run else self.materializations,
            "ontology_lineage_edges_deleted": 0 if dry_run else self.lineage_edges,
            "ontology_relationships_deleted": 0 if dry_run else self.relationships_deleted,
            "ontology_entities_archived": 0 if dry_run else self.entities_archived,
            "ontology_document_contributions_to_delete": self.document_contributions,
            "ontology_tabular_contributions_to_delete": self.tabular_contributions,
            "ontology_entity_contributions_to_delete": self.entity_contributions,
            "ontology_relationship_contributions_to_delete": self.relationship_contributions,
            "ontology_property_provenance_to_delete": self.property_provenance,
            "ontology_entity_profiles_to_delete": self.entity_profiles,
            "ontology_graph_fact_proposals_to_delete": self.graph_fact_proposals,
            "ontology_projection_runs_to_delete": self.projection_runs,
            "ontology_resolution_decisions_to_delete": self.resolution_decisions,
            "ontology_merge_history_to_delete": self.merge_history,
            "ontology_profiles_to_delete": self.tabular_profiles,
            "ontology_proposals_to_delete": self.tabular_proposals,
            "ontology_mappings_to_delete": self.tabular_mappings,
            "ontology_materialization_runs_to_delete": self.tabular_materialization_runs,
            "ontology_time_series_refs_to_delete": self.time_series_refs,
            "ontology_materializations_to_delete": self.materializations,
            "ontology_lineage_edges_to_delete": self.lineage_edges,
            "ontology_relationships_to_delete": self.relationships_deleted,
            "ontology_entities_to_archive": self.entities_archived,
            "ontology_entity_vectors_to_delete": len(self.entity_vector_ids),
        }
