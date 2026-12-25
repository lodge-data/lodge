"""Index high-volume ontology foreign keys for cleanup.

Revision ID: 0286
Revises: 0285
Create Date: 2026-06-08
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0286"
down_revision: Union[str, None] = "0285"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_index(
        "ix_entity_resolution_candidates_source_entity",
        "entity_resolution_candidates",
        ["source_entity_id"],
    )
    op.create_index(
        "ix_entity_resolution_candidates_candidate_entity",
        "entity_resolution_candidates",
        ["candidate_entity_id"],
    )
    op.create_index(
        "ix_entity_resolution_decision_source_entity",
        "entity_resolution_decisions",
        ["source_entity_id"],
    )
    op.create_index(
        "ix_entity_resolution_decision_candidate_entity",
        "entity_resolution_decisions",
        ["candidate_entity_id"],
    )
    op.create_index(
        "ix_entity_resolution_decision_winner_entity",
        "entity_resolution_decisions",
        ["winner_entity_id"],
    )
    op.create_index(
        "ix_entity_graph_revision_memberships_canonical_entity",
        "entity_graph_revision_memberships",
        ["canonical_entity_id"],
    )
    op.create_index(
        "ix_entity_graph_revision_memberships_source_decision",
        "entity_graph_revision_memberships",
        ["source_decision_id"],
    )
    op.create_index(
        "ix_entity_identifier_claims_entity_id",
        "entity_identifier_claims",
        ["entity_id"],
    )
    op.create_index(
        "ix_ontology_entity_contrib_canonical_entity",
        "ontology_entity_contributions",
        ["canonical_entity_id"],
    )
    op.create_index(
        "ix_ontology_property_prov_entity",
        "ontology_property_provenance",
        ["entity_id"],
    )
    op.create_index(
        "ix_ontology_graph_fact_proposals_from_entity",
        "ontology_graph_fact_proposals",
        ["from_entity_id"],
    )
    op.create_index(
        "ix_ontology_graph_fact_proposals_to_entity",
        "ontology_graph_fact_proposals",
        ["to_entity_id"],
    )
    op.create_index(
        "ix_ontology_graph_fact_proposals_target_entity_id",
        "ontology_graph_fact_proposals",
        ["target_entity_id"],
    )
    op.create_index(
        "ix_ontology_graph_fact_proposals_relationship_contribution",
        "ontology_graph_fact_proposals",
        ["relationship_contribution_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_ontology_graph_fact_proposals_relationship_contribution",
        table_name="ontology_graph_fact_proposals",
    )
    op.drop_index(
        "ix_ontology_graph_fact_proposals_target_entity_id",
        table_name="ontology_graph_fact_proposals",
    )
    op.drop_index(
        "ix_ontology_graph_fact_proposals_to_entity",
        table_name="ontology_graph_fact_proposals",
    )
    op.drop_index(
        "ix_ontology_graph_fact_proposals_from_entity",
        table_name="ontology_graph_fact_proposals",
    )
    op.drop_index("ix_ontology_property_prov_entity", table_name="ontology_property_provenance")
    op.drop_index(
        "ix_ontology_entity_contrib_canonical_entity",
        table_name="ontology_entity_contributions",
    )
    op.drop_index(
        "ix_entity_identifier_claims_entity_id",
        table_name="entity_identifier_claims",
    )
    op.drop_index(
        "ix_entity_graph_revision_memberships_source_decision",
        table_name="entity_graph_revision_memberships",
    )
    op.drop_index(
        "ix_entity_graph_revision_memberships_canonical_entity",
        table_name="entity_graph_revision_memberships",
    )
    op.drop_index(
        "ix_entity_resolution_decision_winner_entity",
        table_name="entity_resolution_decisions",
    )
    op.drop_index(
        "ix_entity_resolution_decision_candidate_entity",
        table_name="entity_resolution_decisions",
    )
    op.drop_index(
        "ix_entity_resolution_decision_source_entity",
        table_name="entity_resolution_decisions",
    )
    op.drop_index(
        "ix_entity_resolution_candidates_candidate_entity",
        table_name="entity_resolution_candidates",
    )
    op.drop_index(
        "ix_entity_resolution_candidates_source_entity",
        table_name="entity_resolution_candidates",
    )
