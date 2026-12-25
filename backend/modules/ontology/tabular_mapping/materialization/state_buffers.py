"""Release one persisted window without changing durable scratch bookkeeping."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from backend.modules.ontology.tabular_mapping.materialization.state import MaterializedRows


def clear_pending_row_writes(self: MaterializedRows) -> None:
    self.pending_relationship_ids.clear()
    self.materialized_entities.clear()
    self.pending_entity_property_provenance.clear()
    self.pending_relationship_property_provenance.clear()
    self.pending_entity_lineage.clear()
    self.pending_new_entities.clear()
    self.pending_new_entity_values.clear()
    self.pending_existing_entity_update_values.clear()
    self.pending_new_relationships.clear()
    self.pending_new_relationship_values.clear()
    for edge in self.pending_new_relationship_edges:
        edge.persisted = True
    self.pending_new_relationship_edges.clear()
    self.pending_relationship_contributions.clear()
    self.pending_relationship_contribution_values.clear()
    self.pending_tabular_relationship_assertion_values.clear()
    self.pending_tabular_relationship_bundle_values.clear()
    self.relationship_bundles_by_row_key.clear()
    self.relationship_bundle_observation_index.clear()
    self.relationship_observation_intervals.clear()
    self.pending_relationship_contribution_updates.clear()
    self.relationship_contribution_update_index.clear()
    self.pending_tabular_contributions.clear()
    self.pending_tabular_contribution_values.clear()
    self.pending_identifier_claim_values.clear()
    self.pending_reused_identifier_claim_values.clear()
