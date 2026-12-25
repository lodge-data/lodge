"""Keep branch-purge foreign-key indexes in SQLModel metadata.

Many of these indexes were added by earlier migrations without matching model
metadata. Tests create tables from metadata, so the architecture contract must
see the same indexes as a migrated database. The 0616 migration adds the indexes
that were absent from both schemas.
"""

from __future__ import annotations

from sqlalchemy import Index
from sqlmodel import SQLModel

# Child table, referencing column, production index name. A leading column
# index prevents a child-table scan for each cascading parent delete.
_BRANCH_PURGE_FK_INDEXES = (
    ("agent_project_assets", "conversation_id", "ix_agent_project_assets_conversation_id"),
    ("asset_comments", "parent_id", "ix_asset_comments_parent_id"),
    ("data_table_files", "begin_transaction_id", "ix_data_table_files_begin_transaction_id"),
    ("data_table_files", "end_transaction_id", "ix_data_table_files_end_transaction_id"),
    (
        "data_table_identity_file_indexes",
        "builder_run_id",
        "ix_data_table_identity_file_indexes_builder_run_id",
    ),
    ("data_table_identity_file_indexes", "file_id", "ix_data_table_identity_file_indexes_file_id"),
    (
        "data_table_restore_runs",
        "restored_transaction_id",
        "ix_data_table_restore_runs_restored_transaction_id",
    ),
    ("data_tables", "live_transaction_id", "ix_data_tables_live_transaction_id"),
    (
        "entity_graph_revisions",
        "parent_revision_id",
        "ix_entity_graph_revisions_parent_revision_id",
    ),
    ("entity_graph_revisions", "source_run_id", "ix_entity_graph_revisions_source_run_id"),
    (
        "entity_identifier_claims",
        "projection_run_id",
        "ix_entity_identifier_claims_projection_run_id",
    ),
    (
        "entity_resolution_decisions",
        "proposed_by_run_id",
        "ix_entity_resolution_decisions_proposed_by_run_id",
    ),
    ("entity_tabular_contributions", "mapping_id", "ix_entity_tabular_contributions_mapping_id"),
    (
        "entity_tabular_contributions",
        "source_transaction_id",
        "ix_entity_tabular_contributions_source_transaction_id",
    ),
    (
        "entity_timeseries_property_refs",
        "materialization_run_id",
        "ix_entity_timeseries_property_refs_materialization_run_id",
    ),
    (
        "entity_timeseries_source_ref_coverage",
        "materialization_run_id",
        "ix_entity_timeseries_source_ref_coverage_materialization_run_id",
    ),
    (
        "ontology_graph_fact_proposals",
        "superseded_by_id",
        "ix_ontology_graph_fact_proposals_superseded_by_id",
    ),
    (
        "ontology_property_provenance",
        "document_chunk_id",
        "ix_ontology_property_provenance_document_chunk_id",
    ),
    (
        "ontology_property_provenance",
        "materialization_run_id",
        "ix_ontology_property_provenance_materialization_run_id",
    ),
    (
        "ontology_property_provenance",
        "source_transaction_id",
        "ix_ontology_property_provenance_source_transaction_id",
    ),
    (
        "ontology_raw_observations",
        "materialization_run_id",
        "ix_ontology_raw_observations_materialization_run_id",
    ),
    (
        "ontology_raw_observations",
        "projection_run_id",
        "ix_ontology_raw_observations_projection_run_id",
    ),
    (
        "ontology_raw_observations",
        "recovered_projection_run_id",
        "ix_ontology_raw_observations_recovered_projection_run_id",
    ),
    (
        "ontology_source_watchers",
        "last_source_transaction_id",
        "ix_ontology_source_watchers_last_source_transaction_id",
    ),
    (
        "ontology_source_watchers",
        "materialization_run_id",
        "ix_ontology_source_watchers_materialization_run_id",
    ),
    ("site_model_entity_geometries", "entity_id", "ix_site_model_entity_geometries_entity_id"),
    (
        "site_model_entity_geometries",
        "projection_run_id",
        "ix_site_model_entity_geometries_projection_run_id",
    ),
    ("site_model_versions", "facility_entity_id", "ix_site_model_versions_facility_entity_id"),
    (
        "spatial_frame_transform_reviews",
        "site_model_id",
        "ix_spatial_frame_transform_reviews_site_model_id",
    ),
    ("spatial_frame_transforms", "child_entity_id", "ix_spatial_frame_transforms_child_entity_id"),
    (
        "spatial_frame_transforms",
        "parent_entity_id",
        "ix_spatial_frame_transforms_parent_entity_id",
    ),
    (
        "spatial_frame_transforms",
        "projection_run_id",
        "ix_spatial_frame_transforms_projection_run_id",
    ),
    (
        "tabular_materialization_run_cursors",
        "projection_run_id",
        "ix_tabular_materialization_run_cursors_projection_run",
    ),
    ("tabular_ontology_mappings", "proposal_id", "ix_tabular_ontology_mappings_proposal_id"),
    (
        "tabular_ontology_materialization_runs",
        "source_transaction_id",
        "ix_tabular_ontology_materialization_runs_source_transaction_id",
    ),
    (
        "tabular_ontology_profiles",
        "source_transaction_id",
        "ix_tabular_ontology_profiles_source_transaction_id",
    ),
    (
        "tabular_ontology_property_index_runs",
        "mapping_id",
        "ix_tabular_ontology_property_index_runs_mapping_id",
    ),
    ("term_relationships", "related_term_id", "ix_term_relationships_related_term_id"),
    ("term_relationships", "term_id", "ix_term_relationships_term_id"),
    ("transform_approval_proposals", "version_id", "ix_transform_approval_proposals_version_id"),
    ("transforms", "published_version_id", "ix_transform_published_version"),
    ("web_crawl_urls", "source_url_id", "ix_web_crawl_urls_source_url_id"),
    (
        "workflow_agent_task_run_manifests",
        "conversation_id",
        "ix_workflow_agent_task_run_manifests_conversation_id",
    ),
)


def register_branch_purge_fk_indexes() -> None:
    """Mirror branch-purge FK indexes after all model tables are registered."""
    for table_name, column_name, index_name in _BRANCH_PURGE_FK_INDEXES:
        table = SQLModel.metadata.tables[table_name]
        if not any(index.name == index_name for index in table.indexes):
            Index(index_name, table.c[column_name])
