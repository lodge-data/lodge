"""Branch-scope project-owned child and physical-storage rows.

Revision ID: 0394
Revises: 0393
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0394"
down_revision = "0393"
branch_labels = None
depends_on = None

_TABLES = (
    "asset_glossary_terms",
    "asset_health",
    "asset_versions",
    "connector_stream_states",
    "connector_sync_previews",
    "conversation_workspace_tabs",
    "data_table_branches",
    "data_table_checkouts",
    "data_table_files",
    "data_table_stats",
    "data_table_transactions",
    "datatable_schema_snapshots",
    "document_chunks",
    "document_elements",
    "data_quality_rules",
    "entity_resolution_run_leases",
    "messages",
    "network_workspace_entities",
    "quality_runs",
    "term_relationships",
    "transform_tests",
    "user_asset_bookmarks",
)

_PARENT_SCOPE_BACKFILLS = (
    ("asset_glossary_terms", "term_id", "glossary_terms", "id", "simulation_environment_id"),
    (
        "connector_stream_states",
        "connector_id",
        "connector_configs",
        "id",
        "simulation_environment_id",
    ),
    (
        "connector_sync_previews",
        "connector_config_id",
        "connector_configs",
        "id",
        "simulation_environment_id",
    ),
    (
        "conversation_workspace_tabs",
        "conversation_id",
        "conversations",
        "id",
        "simulation_environment_id",
    ),
    ("data_table_branches", "datatable_id", "data_tables", "id", "simulation_environment_id"),
    ("data_table_checkouts", "datatable_id", "data_tables", "id", "simulation_environment_id"),
    ("data_table_files", "datatable_id", "data_tables", "id", "simulation_environment_id"),
    ("data_table_stats", "datatable_id", "data_tables", "id", "simulation_environment_id"),
    (
        "data_table_transactions",
        "datatable_id",
        "data_tables",
        "id",
        "simulation_environment_id",
    ),
    (
        "datatable_schema_snapshots",
        "datatable_id",
        "data_tables",
        "id",
        "simulation_environment_id",
    ),
    ("document_chunks", "document_id", "documents", "id", "simulation_environment_id"),
    ("document_elements", "document_id", "documents", "id", "simulation_environment_id"),
    (
        "entity_resolution_run_leases",
        "run_id",
        "entity_resolution_runs",
        "id",
        "simulation_environment_id",
    ),
    ("messages", "conversation_id", "conversations", "id", "simulation_environment_id"),
    (
        "network_workspace_entities",
        "workspace_id",
        "network_workspaces",
        "id",
        "simulation_environment_id",
    ),
    ("term_relationships", "term_id", "glossary_terms", "id", "simulation_environment_id"),
    ("transform_tests", "transform_id", "transforms", "id", "simulation_environment_id"),
)

_POLYMORPHIC_SCOPE_BACKFILLS = (
    "asset_health",
    "asset_versions",
    "data_quality_rules",
    "quality_runs",
    "user_asset_bookmarks",
)

_BRANCH_UNIQUE_INDEXES = (
    (
        "asset_glossary_terms",
        "uq_asset_term",
        ("tenant_id", "asset_kind", "asset_id", "term_id"),
        None,
        True,
    ),
    (
        "asset_health",
        "uq_asset_health_asset_metric",
        ("tenant_id", "asset_kind", "asset_id", "metric_name"),
        None,
        True,
    ),
    (
        "data_quality_rules",
        "uq_dq_rule_asset_name",
        ("tenant_id", "asset_kind", "asset_id", "name"),
        None,
        True,
    ),
    (
        "agent_engagements",
        "uq_agent_engagements_one_active",
        ("project_id",),
        "status = 'active'",
        False,
    ),
    (
        "conversation_agent_goals",
        "uq_conversation_agent_goals_unfinished",
        ("conversation_id",),
        (
            "status IN ('active','completion_pending','paused','blocked',"
            "'usage_limited','budget_limited')"
        ),
        False,
    ),
    (
        "conversation_workspace_tabs",
        "uq_conversation_workspace_tabs_position",
        ("conversation_id", "position"),
        "closed_at IS NULL",
        False,
    ),
    (
        "conversation_workspace_tabs",
        "uq_conversation_workspace_tabs_workspace",
        ("conversation_id", "workspace_kind", "workspace_id"),
        "closed_at IS NULL",
        False,
    ),
    (
        "data_table_branches",
        "uq_data_table_branches_default_per_datatable",
        ("datatable_id",),
        "is_default",
        False,
    ),
    (
        "network_mappings",
        "uq_network_mappings_source_transform_id",
        ("source_transform_id",),
        "source_transform_id IS NOT NULL",
        False,
    ),
    (
        "term_relationships",
        "uq_term_relationship",
        ("tenant_id", "term_id", "related_term_id", "relationship_type"),
        None,
        True,
    ),
    (
        "tabular_ontology_materialization_runs",
        "uq_tabular_ontology_runs_active_mapping",
        ("mapping_id",),
        "status IN ('queued', 'running')",
        False,
    ),
)

_BRANCH_UNIQUE_CONSTRAINTS = (
    (
        "asset_graph_executions",
        "uq_asset_graph_execution_dedupe_key",
        ("dedupe_key",),
        False,
    ),
    (
        "asset_versions",
        "uq_asset_version_number",
        ("asset_kind", "asset_id", "version_number"),
        False,
    ),
    (
        "user_asset_bookmarks",
        "uq_user_asset_bookmarks_user_asset",
        ("user_id", "asset_kind", "asset_id"),
        False,
    ),
    (
        "data_table_branches",
        "uq_data_table_branch_datatable_name",
        ("datatable_id", "name"),
        False,
    ),
    (
        "data_table_checkouts",
        "uq_data_table_checkout_datatable_user",
        ("datatable_id", "user_id"),
        False,
    ),
    (
        "data_table_transactions",
        "uq_dtt_datatable_idempotency",
        ("datatable_id", "idempotency_key"),
        False,
    ),
    (
        "entity_graph_revision_memberships",
        "uq_entity_graph_revision_membership_member",
        ("revision_id", "member_entity_id"),
        False,
    ),
    (
        "entity_resolution_candidates",
        "uq_entity_resolution_candidates_run_pair_source",
        ("run_id", "pair_key", "source_kind"),
        False,
    ),
    (
        "managed_pipeline_definition_versions",
        "uq_managed_pipeline_definition_version",
        ("definition_id", "version"),
        False,
    ),
    (
        "managed_pipeline_nodes",
        "uq_managed_pipeline_node_key",
        ("definition_id", "node_key"),
        False,
    ),
    (
        "managed_pipeline_run_nodes",
        "uq_managed_pipeline_run_node_key",
        ("run_id", "node_key"),
        False,
    ),
    (
        "managed_pipeline_triggers",
        "uq_managed_pipeline_trigger_key",
        ("definition_id", "trigger_key"),
        False,
    ),
    (
        "managed_pipeline_writeback_effects",
        "uq_managed_pipeline_writeback_effect_key",
        ("run_node_id", "effect_key", "target_kind", "target_id"),
        False,
    ),
    (
        "network_workspace_entities",
        "uq_network_workspace_entity",
        ("workspace_id", "entity_id"),
        False,
    ),
    (
        "ontology_extraction_batch_documents",
        "uq_ontology_extraction_batch_documents_batch_doc",
        ("batch_id", "document_id"),
        False,
    ),
    (
        "transform_tests",
        "uq_transform_test_name",
        ("tenant_id", "transform_id", "name"),
        True,
    ),
)


def upgrade() -> None:
    for table in _TABLES:
        op.add_column(
            table,
            sa.Column(
                "simulation_environment_id",
                postgresql.UUID(as_uuid=True),
                nullable=True,
            ),
        )
        op.create_foreign_key(
            f"fk_{table}_project_branch",
            table,
            "simulation_environments",
            ["simulation_environment_id"],
            ["id"],
            ondelete="CASCADE",
        )
        op.create_index(
            f"ix_{table}_simulation_environment_id",
            table,
            ["simulation_environment_id"],
        )
    for child, child_key, parent, parent_key, parent_scope in _PARENT_SCOPE_BACKFILLS:
        op.execute(
            f"""
            UPDATE {child} AS child
            SET simulation_environment_id = parent.{parent_scope}
            FROM {parent} AS parent
            WHERE child.{child_key} = parent.{parent_key}
              AND parent.{parent_scope} IS NOT NULL
            """
        )
    # Polymorphic children have no FK to one concrete asset table. The branch
    # working tree is the authoritative cross-kind owner index for their
    # historical rows.
    for table in ("asset_glossary_terms", *_POLYMORPHIC_SCOPE_BACKFILLS):
        op.execute(
            f"""
            UPDATE {table} AS child
            SET simulation_environment_id = change.environment_id
            FROM project_branch_changes AS change
            WHERE child.simulation_environment_id IS NULL
              AND child.asset_kind = change.resource_kind
              AND child.asset_id = change.resource_id
            """
        )
    for table, name, columns, where, _old_nulls_not_distinct in _BRANCH_UNIQUE_INDEXES:
        op.drop_index(name, table_name=table)
        op.create_index(
            name,
            table,
            [*columns, "simulation_environment_id"],
            unique=True,
            postgresql_nulls_not_distinct=True,
            postgresql_where=sa.text(where) if where else None,
        )
    for table, name, columns, _old_nulls_not_distinct in _BRANCH_UNIQUE_CONSTRAINTS:
        op.drop_constraint(name, table, type_="unique")
        op.create_unique_constraint(
            name,
            table,
            [*columns, "simulation_environment_id"],
            postgresql_nulls_not_distinct=True,
        )


def downgrade() -> None:
    for table, name, columns, old_nulls_not_distinct in reversed(
        _BRANCH_UNIQUE_CONSTRAINTS
    ):
        op.drop_constraint(name, table, type_="unique")
        op.create_unique_constraint(
            name,
            table,
            list(columns),
            postgresql_nulls_not_distinct=old_nulls_not_distinct,
        )
    for table, name, columns, where, old_nulls_not_distinct in reversed(
        _BRANCH_UNIQUE_INDEXES
    ):
        op.drop_index(name, table_name=table)
        op.create_index(
            name,
            table,
            list(columns),
            unique=True,
            postgresql_nulls_not_distinct=old_nulls_not_distinct,
            postgresql_where=sa.text(where) if where else None,
        )
    for table in reversed(_TABLES):
        # IF EXISTS keeps downgrade recoverable if a development database was
        # left on an earlier draft of this still-unreleased migration.
        op.execute(
            sa.text(
                f'DROP INDEX IF EXISTS "ix_{table}_simulation_environment_id"'
            )
        )
        op.execute(
            sa.text(
                f'ALTER TABLE "{table}" '
                f'DROP CONSTRAINT IF EXISTS "fk_{table}_project_branch"'
            )
        )
        op.execute(
            sa.text(
                f'ALTER TABLE "{table}" '
                'DROP COLUMN IF EXISTS "simulation_environment_id"'
            )
        )
