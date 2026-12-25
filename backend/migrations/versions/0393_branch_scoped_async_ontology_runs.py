"""Branch-scope ontology extraction and asset-graph execution state.

Revision ID: 0393
Revises: 0392
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0393"
down_revision = "0392"
branch_labels = None
depends_on = None

_TABLES = (
    "asset_collections",
    "asset_comments",
    "asset_custom_field_values",
    "asset_graph_executions",
    "asset_notes",
    "asset_tags",
    "document_workspace_attachments",
    "domain_events",
    "glossary_terms",
    "managed_pipeline_definition_versions",
    "managed_pipeline_nodes",
    "managed_pipeline_triggers",
    "managed_pipeline_run_nodes",
    "managed_pipeline_backfills",
    "managed_pipeline_run_events",
    "managed_pipeline_writeback_effects",
    "ontology_extraction_batches",
    "ontology_extraction_batch_documents",
    "ontology_projection_runs",
    "entity_profiles",
    "entity_document_contributions",
    "ontology_entity_contributions",
    "ontology_relationship_contributions",
    "ontology_property_provenance",
    "ontology_property_values",
    "ontology_graph_fact_proposals",
    "ontology_raw_observations",
    "ontology_source_watchers",
    "ontology_vocabulary_decisions",
    "ontology_operation_events",
    "ontology_operation_type_definitions",
    "ontology_projection_policies",
    "ontology_property_definitions",
    "ontology_schemas",
    "ontology_snapshots",
    "operation_progress",
    "project_asset_pins",
    "reports",
    "tabular_ontology_mapping_purge_runs",
    "tabular_ontology_materialization_runs",
    "tabular_ontology_profiles",
    "tabular_ontology_proposals",
    "entity_tabular_contributions",
    "entity_timeseries_property_refs",
    "workflow_operations",
    "workflow_operation_run_manifests",
    "workflow_agent_task_run_manifests",
    "agent_project_assets",
    "web_corpus_seeds",
    "web_crawl_runs",
    "web_crawl_host_policies",
    "web_crawl_urls",
    "web_crawl_fetches",
    "web_crawl_links",
    "web_corpus_documents",
    "web_corpus_data_tables",
    "web_corpus_classifications",
    "web_corpus_campaign_profiles",
    "agent_engagements",
    "agent_search_explorations",
    "ingestion_jobs",
    "managed_provider_evidence",
    "transform_usage_events",
    "usage_events",
)

_SCOPE_NAME = {
    "asset_collections": "asset_collections",
    "asset_comments": "asset_comments",
    "asset_custom_field_values": "asset_cf_values",
    "asset_graph_executions": "asset_graph_exec",
    "asset_notes": "asset_notes",
    "asset_tags": "asset_tags",
    "document_workspace_attachments": "doc_workspace_attach",
    "domain_events": "domain_events",
    "glossary_terms": "glossary_terms",
    "managed_pipeline_definition_versions": "pipeline_def_versions",
    "managed_pipeline_nodes": "pipeline_nodes",
    "managed_pipeline_triggers": "pipeline_triggers",
    "managed_pipeline_run_nodes": "pipeline_run_nodes",
    "managed_pipeline_backfills": "pipeline_backfills",
    "managed_pipeline_run_events": "pipeline_run_events",
    "managed_pipeline_writeback_effects": "pipeline_writeback",
    "ontology_extraction_batches": "ontology_extract_batch",
    "ontology_extraction_batch_documents": "ontology_extract_doc",
    "ontology_projection_runs": "ontology_projection_runs",
    "entity_profiles": "entity_profiles",
    "entity_document_contributions": "entity_doc_contrib",
    "ontology_entity_contributions": "ontology_entity_contrib",
    "ontology_relationship_contributions": "ontology_rel_contrib",
    "ontology_property_provenance": "ontology_prop_prov",
    "ontology_property_values": "ontology_prop_values",
    "ontology_graph_fact_proposals": "ontology_fact_proposals",
    "ontology_raw_observations": "ontology_raw_obs",
    "ontology_source_watchers": "ontology_source_watchers",
    "ontology_vocabulary_decisions": "ontology_vocab_decisions",
    "ontology_operation_events": "ontology_operation_events",
    "ontology_operation_type_definitions": "ontology_operation_types",
    "ontology_projection_policies": "ontology_projection_policy",
    "ontology_property_definitions": "ontology_property_defs",
    "ontology_schemas": "ontology_schemas",
    "ontology_snapshots": "ontology_snapshots",
    "operation_progress": "operation_progress",
    "project_asset_pins": "project_asset_pins",
    "reports": "reports",
    "tabular_ontology_mapping_purge_runs": "tabular_mapping_purge",
    "tabular_ontology_materialization_runs": "tabular_material_run",
    "tabular_ontology_profiles": "tabular_profiles",
    "tabular_ontology_proposals": "tabular_proposals",
    "entity_tabular_contributions": "entity_tabular_contrib",
    "entity_timeseries_property_refs": "entity_ts_refs",
    "workflow_operations": "workflow_operations",
    "workflow_operation_run_manifests": "workflow_op_manifests",
    "workflow_agent_task_run_manifests": "workflow_agent_manifests",
    "agent_project_assets": "agent_project_assets",
    "web_corpus_seeds": "web_corpus_seeds",
    "web_crawl_runs": "web_crawl_runs",
    "web_crawl_host_policies": "web_crawl_host_policy",
    "web_crawl_urls": "web_crawl_urls",
    "web_crawl_fetches": "web_crawl_fetches",
    "web_crawl_links": "web_crawl_links",
    "web_corpus_documents": "web_corpus_documents",
    "web_corpus_data_tables": "web_corpus_tables",
    "web_corpus_classifications": "web_corpus_classes",
    "web_corpus_campaign_profiles": "web_corpus_campaigns",
    "agent_engagements": "agent_engagements",
    "agent_search_explorations": "agent_search_explore",
    "ingestion_jobs": "ingestion_jobs",
    "managed_provider_evidence": "provider_evidence",
    "transform_usage_events": "transform_usage",
    "usage_events": "usage_events",
}


def _add_scope(table: str) -> None:
    stem = _SCOPE_NAME[table]
    op.add_column(
        table,
        sa.Column(
            "simulation_environment_id",
            postgresql.UUID(as_uuid=True),
            nullable=True,
        ),
    )
    op.create_foreign_key(
        f"fk_{stem}_branch",
        table,
        "simulation_environments",
        ["simulation_environment_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_index(
        f"ix_{stem}_branch",
        table,
        ["simulation_environment_id"],
    )


def upgrade() -> None:
    for table in _TABLES:
        _add_scope(table)

    op.drop_constraint(
        "uq_asset_cf_value_asset_field",
        "asset_custom_field_values",
        type_="unique",
    )
    op.create_unique_constraint(
        "uq_asset_cf_value_asset_field",
        "asset_custom_field_values",
        [
            "project_id",
            "simulation_environment_id",
            "asset_kind",
            "asset_id",
            "field_name",
        ],
        postgresql_nulls_not_distinct=True,
    )
    op.drop_constraint(
        "uq_tabular_ontology_mapping_table_version",
        "tabular_ontology_mappings",
        type_="unique",
    )
    op.create_unique_constraint(
        "uq_tabular_ontology_mapping_table_version",
        "tabular_ontology_mappings",
        [
            "tenant_id",
            "datatable_id",
            "simulation_environment_id",
            "version",
        ],
        postgresql_nulls_not_distinct=True,
    )
    for constraint, table, columns in (
        (
            "uq_entity_profiles_entity",
            "entity_profiles",
            ["tenant_id", "project_id", "simulation_environment_id", "entity_id"],
        ),
        (
            "uq_ontology_entity_contribution_scope",
            "ontology_entity_contributions",
            [
                "tenant_id",
                "project_id",
                "simulation_environment_id",
                "source_asset_kind",
                "source_asset_id",
                "write_scope",
                "contribution_key",
            ],
        ),
        (
            "uq_ontology_relationship_contribution_scope",
            "ontology_relationship_contributions",
            [
                "tenant_id",
                "project_id",
                "simulation_environment_id",
                "source_asset_kind",
                "source_asset_id",
                "write_scope",
                "contribution_key",
            ],
        ),
        (
            "uq_ontology_source_watcher_scope",
            "ontology_source_watchers",
            [
                "tenant_id",
                "project_id",
                "simulation_environment_id",
                "watch_key",
            ],
        ),
        (
            "uq_web_corpus_seeds_corpus_url_hash",
            "web_corpus_seeds",
            ["corpus_id", "simulation_environment_id", "seed_url_hash"],
        ),
        (
            "uq_web_crawl_host_policies_corpus_host",
            "web_crawl_host_policies",
            ["corpus_id", "simulation_environment_id", "host"],
        ),
        (
            "uq_web_crawl_urls_corpus_url_hash",
            "web_crawl_urls",
            ["corpus_id", "simulation_environment_id", "url_hash"],
        ),
        (
            "uq_web_crawl_links_fetch_to_kind",
            "web_crawl_links",
            [
                "from_fetch_id",
                "simulation_environment_id",
                "to_url_hash",
                "link_kind",
            ],
        ),
        (
            "uq_web_corpus_documents_corpus_fetch",
            "web_corpus_documents",
            ["corpus_id", "simulation_environment_id", "fetch_id"],
        ),
        (
            "uq_web_corpus_data_tables_corpus_fetch_table",
            "web_corpus_data_tables",
            [
                "corpus_id",
                "simulation_environment_id",
                "fetch_id",
                "table_index",
            ],
        ),
        (
            "uq_web_corpus_classifications_fetch_model_vertical",
            "web_corpus_classifications",
            [
                "corpus_id",
                "simulation_environment_id",
                "fetch_id",
                "classifier_key",
                "classifier_version",
                "vertical",
            ],
        ),
        (
            "uq_web_corpus_campaign_profiles_corpus_name",
            "web_corpus_campaign_profiles",
            ["corpus_id", "simulation_environment_id", "name"],
        ),
        (
            "uq_ontology_projection_policy_scope",
            "ontology_projection_policies",
            [
                "tenant_id",
                "project_id",
                "simulation_environment_id",
                "source_asset_kind",
                "source_asset_id",
                "target_asset_key",
            ],
        ),
        (
            "uq_ontology_property_def_name",
            "ontology_property_definitions",
            ["tenant_id", "project_id", "simulation_environment_id", "name"],
        ),
        (
            "uq_operation_progress_operation",
            "operation_progress",
            ["operation_kind", "operation_id", "simulation_environment_id"],
        ),
        (
            "uq_managed_provider_evidence_payload",
            "managed_provider_evidence",
            [
                "tenant_id",
                "project_id",
                "simulation_environment_id",
                "provider",
                "operation_kind",
                "query_hash",
                "config_hash",
                "status",
                "payload_hash",
            ],
        ),
    ):
        op.drop_constraint(constraint, table, type_="unique")
        op.create_unique_constraint(
            constraint,
            table,
            columns,
            postgresql_nulls_not_distinct=True,
        )

    # entity_document_contributions holds two mutually exclusive row shapes in
    # one table: an entity contribution leaves relationship_id NULL, and a
    # relationship contribution leaves entity_id NULL. A plain NULLS NOT
    # DISTINCT constraint over either column therefore collapses every row of
    # the *other* shape for a document into one -- on a real corpus that is
    # thousands of rows of provenance, and the migration either fails or
    # destroys evidence depending on which column you look at.
    #
    # Partial indexes give both halves of what is needed: NULLS NOT DISTINCT
    # still applies to simulation_environment_id, so two Main-branch rows
    # collide and branch isolation holds, while the WHERE clause keeps rows of
    # the other shape out of the index entirely.
    for constraint, column in (
        ("uq_entity_doc_contrib_entity", "entity_id"),
        ("uq_entity_doc_contrib_relationship", "relationship_id"),
    ):
        op.drop_constraint(constraint, "entity_document_contributions", type_="unique")
        op.create_index(
            constraint,
            "entity_document_contributions",
            ["tenant_id", "simulation_environment_id", "document_id", column],
            unique=True,
            postgresql_nulls_not_distinct=True,
            postgresql_where=sa.text(f"{column} IS NOT NULL"),
        )
    op.drop_constraint(
        "ontology_schemas_project_id_key",
        "ontology_schemas",
        type_="unique",
    )
    op.create_unique_constraint(
        "uq_ontology_schema_project_branch",
        "ontology_schemas",
        ["project_id", "simulation_environment_id"],
        postgresql_nulls_not_distinct=True,
    )
    op.drop_index(
        "uq_ontology_operation_type_project_name_active",
        table_name="ontology_operation_type_definitions",
    )
    op.create_index(
        "uq_ontology_operation_type_project_name_active",
        "ontology_operation_type_definitions",
        ["tenant_id", "project_id", "simulation_environment_id", "name"],
        unique=True,
        postgresql_nulls_not_distinct=True,
        postgresql_where=sa.text("status = 'active'"),
    )
    op.drop_index(
        "uq_ontology_graph_fact_proposals_key",
        table_name="ontology_graph_fact_proposals",
    )
    op.create_index(
        "uq_ontology_graph_fact_proposals_key",
        "ontology_graph_fact_proposals",
        ["tenant_id", "project_id", "simulation_environment_id", "proposal_key"],
        unique=True,
        postgresql_nulls_not_distinct=True,
    )
    for index_name, columns, where in (
        (
            "ix_ontology_prop_values_entity_property",
            ["entity_id", "property_name", "simulation_environment_id"],
            "entity_id IS NOT NULL",
        ),
        (
            "ix_ontology_prop_values_relationship_property",
            ["relationship_id", "property_name", "simulation_environment_id"],
            "relationship_id IS NOT NULL",
        ),
    ):
        op.drop_index(index_name, table_name="ontology_property_values")
        op.create_index(
            index_name,
            "ontology_property_values",
            columns,
            unique=True,
            postgresql_where=sa.text(where),
            postgresql_nulls_not_distinct=True,
        )
    op.drop_index(
        "ix_entity_ts_refs_entity_property_source",
        table_name="entity_timeseries_property_refs",
    )
    op.create_index(
        "ix_entity_ts_refs_entity_property_source",
        "entity_timeseries_property_refs",
        [
            "entity_id",
            "property_name",
            "mapping_id",
            "simulation_environment_id",
            "identity_filter_key",
        ],
        unique=True,
        postgresql_nulls_not_distinct=True,
    )
    op.drop_constraint("uq_asset_note_asset", "asset_notes", type_="unique")
    op.create_unique_constraint(
        "uq_asset_note_asset",
        "asset_notes",
        ["project_id", "simulation_environment_id", "asset_kind", "asset_id"],
        postgresql_nulls_not_distinct=True,
    )
    op.drop_constraint("uq_asset_tag_asset_label", "asset_tags", type_="unique")
    op.create_unique_constraint(
        "uq_asset_tag_asset_label",
        "asset_tags",
        [
            "project_id",
            "simulation_environment_id",
            "asset_kind",
            "asset_id",
            "label",
        ],
        postgresql_nulls_not_distinct=True,
    )
    op.drop_constraint(
        "uq_project_asset_pin_target",
        "project_asset_pins",
        type_="unique",
    )
    op.create_unique_constraint(
        "uq_project_asset_pin_target",
        "project_asset_pins",
        ["project_id", "simulation_environment_id", "asset_kind", "asset_id"],
        postgresql_nulls_not_distinct=True,
    )
    op.drop_index("uq_glossary_term_scope", table_name="glossary_terms")
    op.create_index(
        "uq_glossary_term_scope",
        "glossary_terms",
        [
            "tenant_id",
            "project_id",
            "simulation_environment_id",
            "parent_id",
            "term",
        ],
        unique=True,
        postgresql_nulls_not_distinct=True,
    )
    op.drop_index(
        "uq_asset_collection_project_visible_name",
        table_name="asset_collections",
    )
    op.create_index(
        "uq_asset_collection_project_visible_name",
        "asset_collections",
        ["project_id", "simulation_environment_id", "name"],
        unique=True,
        postgresql_where=sa.text("visibility = 'project' AND archived_at IS NULL"),
        postgresql_nulls_not_distinct=True,
    )
    op.drop_index(
        "uq_asset_collection_private_owner_name",
        table_name="asset_collections",
    )
    op.create_index(
        "uq_asset_collection_private_owner_name",
        "asset_collections",
        ["project_id", "simulation_environment_id", "created_by", "name"],
        unique=True,
        postgresql_where=sa.text("visibility = 'private' AND archived_at IS NULL"),
        postgresql_nulls_not_distinct=True,
    )
    op.drop_index(
        "uq_workflow_operations_project_name_active",
        table_name="workflow_operations",
    )
    op.create_index(
        "uq_workflow_operations_project_name_active",
        "workflow_operations",
        ["project_id", "simulation_environment_id", "name"],
        unique=True,
        postgresql_where=sa.text("archived_at IS NULL"),
        postgresql_nulls_not_distinct=True,
    )

    op.execute(
        """
        UPDATE asset_graph_executions
        SET dedupe_key =
            COALESCE(tenant_id::text, 'legacy')
            || chr(31) || 'main'
            || chr(31) || asset_key
            || chr(31) || COALESCE(partition_key, '')
        """
    )


def downgrade() -> None:
    op.drop_index(
        "uq_ontology_operation_type_project_name_active",
        table_name="ontology_operation_type_definitions",
    )
    op.create_index(
        "uq_ontology_operation_type_project_name_active",
        "ontology_operation_type_definitions",
        ["tenant_id", "project_id", "name"],
        unique=True,
        postgresql_nulls_not_distinct=True,
        postgresql_where=sa.text("status = 'active'"),
    )
    op.drop_constraint(
        "uq_ontology_schema_project_branch",
        "ontology_schemas",
        type_="unique",
    )
    op.create_unique_constraint(
        "ontology_schemas_project_id_key",
        "ontology_schemas",
        ["project_id"],
    )
    op.drop_index(
        "uq_workflow_operations_project_name_active",
        table_name="workflow_operations",
    )
    op.create_index(
        "uq_workflow_operations_project_name_active",
        "workflow_operations",
        ["project_id", "name"],
        unique=True,
        postgresql_where=sa.text("archived_at IS NULL"),
    )
    for index_name, columns, where in (
        (
            "ix_ontology_prop_values_entity_property",
            ["entity_id", "property_name"],
            "entity_id IS NOT NULL",
        ),
        (
            "ix_ontology_prop_values_relationship_property",
            ["relationship_id", "property_name"],
            "relationship_id IS NOT NULL",
        ),
    ):
        op.drop_index(index_name, table_name="ontology_property_values")
        op.create_index(
            index_name,
            "ontology_property_values",
            columns,
            unique=True,
            postgresql_where=sa.text(where),
        )
    op.drop_index(
        "uq_ontology_graph_fact_proposals_key",
        table_name="ontology_graph_fact_proposals",
    )
    op.create_index(
        "uq_ontology_graph_fact_proposals_key",
        "ontology_graph_fact_proposals",
        ["tenant_id", "project_id", "proposal_key"],
        unique=True,
        postgresql_nulls_not_distinct=True,
    )
    for constraint, table, columns in (
        (
            "uq_entity_profiles_entity",
            "entity_profiles",
            ["tenant_id", "project_id", "entity_id"],
        ),
        (
            "uq_ontology_entity_contribution_scope",
            "ontology_entity_contributions",
            [
                "tenant_id",
                "project_id",
                "source_asset_kind",
                "source_asset_id",
                "write_scope",
                "contribution_key",
            ],
        ),
        (
            "uq_ontology_relationship_contribution_scope",
            "ontology_relationship_contributions",
            [
                "tenant_id",
                "project_id",
                "source_asset_kind",
                "source_asset_id",
                "write_scope",
                "contribution_key",
            ],
        ),
        (
            "uq_ontology_source_watcher_scope",
            "ontology_source_watchers",
            ["tenant_id", "project_id", "watch_key"],
        ),
        (
            "uq_web_corpus_seeds_corpus_url_hash",
            "web_corpus_seeds",
            ["corpus_id", "seed_url_hash"],
        ),
        (
            "uq_web_crawl_host_policies_corpus_host",
            "web_crawl_host_policies",
            ["corpus_id", "host"],
        ),
        (
            "uq_web_crawl_urls_corpus_url_hash",
            "web_crawl_urls",
            ["corpus_id", "url_hash"],
        ),
        (
            "uq_web_crawl_links_fetch_to_kind",
            "web_crawl_links",
            ["from_fetch_id", "to_url_hash", "link_kind"],
        ),
        (
            "uq_web_corpus_documents_corpus_fetch",
            "web_corpus_documents",
            ["corpus_id", "fetch_id"],
        ),
        (
            "uq_web_corpus_data_tables_corpus_fetch_table",
            "web_corpus_data_tables",
            ["corpus_id", "fetch_id", "table_index"],
        ),
        (
            "uq_web_corpus_classifications_fetch_model_vertical",
            "web_corpus_classifications",
            [
                "corpus_id",
                "fetch_id",
                "classifier_key",
                "classifier_version",
                "vertical",
            ],
        ),
        (
            "uq_web_corpus_campaign_profiles_corpus_name",
            "web_corpus_campaign_profiles",
            ["corpus_id", "name"],
        ),
        (
            "uq_ontology_projection_policy_scope",
            "ontology_projection_policies",
            [
                "tenant_id",
                "project_id",
                "source_asset_kind",
                "source_asset_id",
                "target_asset_key",
            ],
        ),
        (
            "uq_ontology_property_def_name",
            "ontology_property_definitions",
            ["tenant_id", "project_id", "name"],
        ),
        (
            "uq_operation_progress_operation",
            "operation_progress",
            ["operation_kind", "operation_id"],
        ),
        (
            "uq_managed_provider_evidence_payload",
            "managed_provider_evidence",
            [
                "tenant_id",
                "project_id",
                "provider",
                "operation_kind",
                "query_hash",
                "config_hash",
                "status",
                "payload_hash",
            ],
        ),
    ):
        op.drop_constraint(constraint, table, type_="unique")
        op.create_unique_constraint(
            constraint,
            table,
            columns,
            postgresql_nulls_not_distinct=True,
        )
    op.drop_index(
        "ix_entity_ts_refs_entity_property_source",
        table_name="entity_timeseries_property_refs",
    )
    op.create_index(
        "ix_entity_ts_refs_entity_property_source",
        "entity_timeseries_property_refs",
        ["entity_id", "property_name", "mapping_id", "identity_filter_key"],
        unique=True,
    )
    op.drop_constraint(
        "uq_tabular_ontology_mapping_table_version",
        "tabular_ontology_mappings",
        type_="unique",
    )
    op.create_unique_constraint(
        "uq_tabular_ontology_mapping_table_version",
        "tabular_ontology_mappings",
        ["tenant_id", "datatable_id", "version"],
    )
    op.drop_index(
        "uq_asset_collection_private_owner_name",
        table_name="asset_collections",
    )
    op.create_index(
        "uq_asset_collection_private_owner_name",
        "asset_collections",
        ["project_id", "created_by", "name"],
        unique=True,
        postgresql_where=sa.text("visibility = 'private' AND archived_at IS NULL"),
    )
    op.drop_index(
        "uq_asset_collection_project_visible_name",
        table_name="asset_collections",
    )
    op.create_index(
        "uq_asset_collection_project_visible_name",
        "asset_collections",
        ["project_id", "name"],
        unique=True,
        postgresql_where=sa.text("visibility = 'project' AND archived_at IS NULL"),
    )
    op.drop_index("uq_glossary_term_scope", table_name="glossary_terms")
    op.create_index(
        "uq_glossary_term_scope",
        "glossary_terms",
        ["tenant_id", "project_id", "parent_id", "term"],
        unique=True,
        postgresql_nulls_not_distinct=True,
    )
    for constraint, table, columns in (
        (
            "uq_project_asset_pin_target",
            "project_asset_pins",
            ["project_id", "asset_kind", "asset_id"],
        ),
        (
            "uq_asset_tag_asset_label",
            "asset_tags",
            ["project_id", "asset_kind", "asset_id", "label"],
        ),
        (
            "uq_asset_note_asset",
            "asset_notes",
            ["project_id", "asset_kind", "asset_id"],
        ),
        (
            "uq_asset_cf_value_asset_field",
            "asset_custom_field_values",
            ["project_id", "asset_kind", "asset_id", "field_name"],
        ),
    ):
        op.drop_constraint(constraint, table, type_="unique")
        op.create_unique_constraint(
            constraint,
            table,
            columns,
        )

    # Upgrade leaves these two as partial indexes rather than constraints, so
    # they come back the way they went in: dropped as indexes, restored as the
    # plain pre-branch uniques.
    for constraint, column in (
        ("uq_entity_doc_contrib_entity", "entity_id"),
        ("uq_entity_doc_contrib_relationship", "relationship_id"),
    ):
        op.drop_index(constraint, table_name="entity_document_contributions")
        op.create_unique_constraint(
            constraint,
            "entity_document_contributions",
            ["tenant_id", "document_id", column],
        )

    op.execute(
        """
        UPDATE asset_graph_executions
        SET dedupe_key =
            COALESCE(tenant_id::text, 'legacy')
            || chr(31) || asset_key
            || chr(31) || COALESCE(partition_key, '')
        """
    )
    for table in reversed(_TABLES):
        stem = _SCOPE_NAME[table]
        op.drop_index(
            f"ix_{stem}_branch",
            table_name=table,
        )
        op.drop_constraint(
            f"fk_{stem}_branch",
            table,
            type_="foreignkey",
        )
        op.drop_column(table, "simulation_environment_id")
