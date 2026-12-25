"""Project branch isolation and Git-style commits.

Revision ID: 0392
Revises: 0391
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0392"
down_revision = "0391"
branch_labels = None
depends_on = None

_SCOPED_TABLES = (
    "asset_edges",
    "asset_materializations",
    "asset_edge_corrections",
    "asset_provenance_operations",
    "asset_unit_provenance",
    "workspace_snapshots",
    "collab_documents",
    "conversations",
    "transform_approval_proposals",
    "connector_configs",
    "documents",
    "web_corpora",
    "network_mappings",
    "network_graph_projections",
    "document_workspaces",
    "network_workspaces",
    "spreadsheet_workspaces",
    "ontology_workspaces",
    "operations_workspaces",
    "published_datasets",
    "transforms",
    "ontology_type_embeddings",
    "entity_resolution_contracts",
    "entity_resolution_runs",
    "entity_resolution_candidates",
    "entity_resolution_decisions",
    "entity_merge_history",
    "entity_graph_revisions",
    "entity_graph_revision_memberships",
    "entity_resolution_checkpoints",
)


def _add_environment_scope(table: str) -> None:
    op.add_column(
        table,
        sa.Column(
            "simulation_environment_id",
            postgresql.UUID(as_uuid=True),
            nullable=True,
        ),
    )
    op.create_foreign_key(
        f"fk_{table}_simulation_environment",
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


def upgrade() -> None:
    for table in _SCOPED_TABLES:
        _add_environment_scope(table)

    # ``managed_pipeline_definitions`` is itself the workflow automation
    # workspace. Older branch writers recorded both a synthetic ``automation``
    # change and the canonical registry kind for the same row. Collapse that
    # alias before commits make resource identity immutable.
    op.execute(
        """
        DELETE FROM project_branch_changes legacy
        USING project_branch_changes canonical
        WHERE legacy.environment_id = canonical.environment_id
          AND legacy.resource_id = canonical.resource_id
          AND legacy.resource_kind = 'automation'
          AND canonical.resource_kind = 'workflow_automation'
        """
    )
    op.execute(
        """
        UPDATE project_branch_changes
        SET resource_kind = 'workflow_automation'
        WHERE resource_kind = 'automation'
        """
    )

    op.create_foreign_key(
        "fk_conversation_agent_goals_simulation_environment",
        "conversation_agent_goals",
        "simulation_environments",
        ["simulation_environment_id"],
        ["id"],
        ondelete="CASCADE",
    )

    op.add_column(
        "entity_embeddings",
        sa.Column("test_run_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_foreign_key(
        "fk_entity_embeddings_test_run",
        "entity_embeddings",
        "simulation_environments",
        ["test_run_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_index(
        "ix_entity_embeddings_test_run_id",
        "entity_embeddings",
        ["test_run_id"],
        postgresql_where=sa.text("test_run_id IS NOT NULL"),
    )
    op.drop_constraint(
        "uq_entity_embeddings_entity_model",
        "entity_embeddings",
        type_="unique",
    )
    op.create_unique_constraint(
        "uq_entity_embeddings_entity_model",
        "entity_embeddings",
        ["entity_id", "model_version", "test_run_id"],
        postgresql_nulls_not_distinct=True,
    )
    op.drop_index("ix_entity_embeddings_scope", table_name="entity_embeddings")
    op.create_index(
        "ix_entity_embeddings_scope",
        "entity_embeddings",
        [
            "tenant_id",
            "project_id",
            "entity_type_name",
            "model_version",
            "test_run_id",
        ],
    )
    op.drop_constraint(
        "uq_ontology_type_embeddings_scope",
        "ontology_type_embeddings",
        type_="unique",
    )
    op.create_unique_constraint(
        "uq_ontology_type_embeddings_scope",
        "ontology_type_embeddings",
        [
            "tenant_id",
            "project_id",
            "simulation_environment_id",
            "kind",
            "type_name",
            "model_version",
        ],
        postgresql_nulls_not_distinct=True,
    )

    op.add_column(
        "entity_identifier_claims",
        sa.Column("test_run_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_foreign_key(
        "fk_entity_identifier_claims_test_run",
        "entity_identifier_claims",
        "simulation_environments",
        ["test_run_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_index(
        "ix_entity_identifier_claims_test_run_id",
        "entity_identifier_claims",
        ["test_run_id"],
    )

    op.drop_constraint(
        "uq_entity_resolution_contract_version",
        "entity_resolution_contracts",
        type_="unique",
    )
    op.create_unique_constraint(
        "uq_entity_resolution_contract_version",
        "entity_resolution_contracts",
        [
            "tenant_id",
            "project_id",
            "simulation_environment_id",
            "entity_type_name",
            "version",
        ],
        postgresql_nulls_not_distinct=True,
    )
    op.drop_index(
        "uq_entity_resolution_runs_one_active_root_per_contract",
        table_name="entity_resolution_runs",
    )
    op.create_index(
        "uq_entity_resolution_runs_one_active_root_per_contract",
        "entity_resolution_runs",
        ["project_id", "contract_id", "simulation_environment_id"],
        unique=True,
        postgresql_where=sa.text(
            "status IN ('queued', 'running', 'cancelling') "
            "AND engine <> 'graph_repair' "
            "AND (metadata_json #>> '{resolution_cycle,cycle_run_id}') IS NULL"
        ),
        postgresql_nulls_not_distinct=True,
    )
    op.drop_index(
        "uq_entity_resolution_decision_pair",
        table_name="entity_resolution_decisions",
    )
    op.create_index(
        "uq_entity_resolution_decision_pair",
        "entity_resolution_decisions",
        [
            "tenant_id",
            "project_id",
            "simulation_environment_id",
            "entity_type_name",
            "pair_key",
        ],
        unique=True,
        postgresql_nulls_not_distinct=True,
    )
    op.drop_constraint(
        "uq_entity_graph_revision_number",
        "entity_graph_revisions",
        type_="unique",
    )
    op.create_unique_constraint(
        "uq_entity_graph_revision_number",
        "entity_graph_revisions",
        [
            "tenant_id",
            "project_id",
            "simulation_environment_id",
            "revision_number",
        ],
        postgresql_nulls_not_distinct=True,
    )
    op.drop_index(
        "uq_entity_graph_revision_one_active",
        table_name="entity_graph_revisions",
    )
    op.create_index(
        "uq_entity_graph_revision_one_active",
        "entity_graph_revisions",
        ["tenant_id", "project_id", "simulation_environment_id"],
        unique=True,
        postgresql_where=sa.text("status = 'active'"),
        postgresql_nulls_not_distinct=True,
    )
    op.drop_index(
        "uq_entity_resolution_checkpoint_input",
        table_name="entity_resolution_checkpoints",
    )
    op.create_index(
        "uq_entity_resolution_checkpoint_input",
        "entity_resolution_checkpoints",
        [
            "tenant_id",
            "project_id",
            "simulation_environment_id",
            "checkpoint_kind",
            "input_digest",
        ],
        unique=True,
        postgresql_nulls_not_distinct=True,
    )

    for table in (
        "asset_materializations",
        "asset_edge_corrections",
        "workspace_snapshots",
        "transform_approval_proposals",
    ):
        op.add_column(
            table,
            sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=True),
        )
        op.create_foreign_key(
            f"fk_{table}_project_branch_scope",
            table,
            "projects",
            ["project_id"],
            ["id"],
            ondelete="CASCADE",
        )
        op.create_index(f"ix_{table}_project_id", table, ["project_id"])

    op.drop_constraint(
        "uq_asset_edge_endpoints_type",
        "asset_edges",
        type_="unique",
    )
    op.create_unique_constraint(
        "uq_asset_edge_endpoints_type",
        "asset_edges",
        [
            "tenant_id",
            "simulation_environment_id",
            "upstream_kind",
            "upstream_id",
            "downstream_kind",
            "downstream_id",
            "edge_type",
            "locator",
            "downstream_locator",
        ],
        postgresql_nulls_not_distinct=True,
    )
    op.drop_index(
        "ux_asset_unit_provenance_current_key",
        table_name="asset_unit_provenance",
    )
    op.create_index(
        "ux_asset_unit_provenance_current_key",
        "asset_unit_provenance",
        [
            "tenant_id",
            "simulation_environment_id",
            "asset_kind",
            "asset_id",
            "unit_key",
        ],
        unique=True,
        postgresql_nulls_not_distinct=True,
    )
    op.drop_constraint(
        "uq_collab_document_asset_key",
        "collab_documents",
        type_="unique",
    )
    op.create_unique_constraint(
        "uq_collab_document_asset_key",
        "collab_documents",
        [
            "project_id",
            "simulation_environment_id",
            "asset_kind",
            "asset_id",
            "doc_key",
        ],
        postgresql_nulls_not_distinct=True,
    )
    op.drop_constraint(
        "uq_managed_pipeline_run_key",
        "managed_pipeline_runs",
        type_="unique",
    )
    op.create_unique_constraint(
        "uq_managed_pipeline_run_key",
        "managed_pipeline_runs",
        [
            "tenant_id",
            "project_id",
            "simulation_environment_id",
            "run_key",
        ],
        postgresql_nulls_not_distinct=True,
    )
    op.drop_index(
        "uq_transform_approval_one_pending",
        table_name="transform_approval_proposals",
    )
    op.create_index(
        "uq_transform_approval_one_pending",
        "transform_approval_proposals",
        ["transform_id", "simulation_environment_id"],
        unique=True,
        postgresql_where=sa.text("status = 'pending'"),
        postgresql_nulls_not_distinct=True,
    )
    op.drop_constraint(
        "uq_web_corpora_scope_name",
        "web_corpora",
        type_="unique",
    )
    op.create_unique_constraint(
        "uq_web_corpora_scope_name",
        "web_corpora",
        [
            "tenant_id",
            "project_id",
            "name",
            "simulation_environment_id",
        ],
        postgresql_nulls_not_distinct=True,
    )
    op.drop_constraint(
        "uq_transform_project_name",
        "transforms",
        type_="unique",
    )
    op.create_unique_constraint(
        "uq_transform_project_name",
        "transforms",
        [
            "tenant_id",
            "project_id",
            "display_name",
            "simulation_environment_id",
        ],
        postgresql_nulls_not_distinct=True,
    )

    op.execute("UPDATE simulation_environments SET status = 'active' WHERE status = 'proposed'")
    op.drop_constraint(
        "ck_simulation_environment_status",
        "simulation_environments",
        type_="check",
    )
    op.create_check_constraint(
        "ck_simulation_environment_status",
        "simulation_environments",
        "status IN ('active','merging','merged','discarding','discarded','archived')",
    )

    op.add_column(
        "project_branch_changes",
        sa.Column(
            "staged",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )
    op.add_column(
        "project_branch_changes",
        sa.Column("staged_fingerprint", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "project_branch_changes",
        sa.Column("committed_fingerprint", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "project_branch_changes",
        sa.Column("staged_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "project_branch_changes",
        sa.Column("staged_by", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_foreign_key(
        "fk_project_branch_changes_staged_by",
        "project_branch_changes",
        "users",
        ["staged_by"],
        ["id"],
        ondelete="SET NULL",
    )
    op.drop_index(
        "ix_project_branch_changes_environment",
        table_name="project_branch_changes",
    )
    op.drop_constraint(
        "ck_project_branch_change_disposition",
        "project_branch_changes",
        type_="check",
    )
    op.drop_column("project_branch_changes", "disposition")
    op.create_index(
        "ix_project_branch_changes_environment",
        "project_branch_changes",
        ["environment_id", "updated_at"],
    )

    op.create_table(
        "project_branch_commits",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("environment_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("parent_commit_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("message", sa.String(length=512), nullable=False),
        sa.Column("tree_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["environment_id"],
            ["simulation_environments.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["parent_commit_id"],
            ["project_branch_commits.id"],
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_project_branch_commits_environment",
        "project_branch_commits",
        ["environment_id", "created_at"],
    )
    op.create_index(
        "ix_project_branch_commits_project_id",
        "project_branch_commits",
        ["project_id"],
    )
    op.create_index(
        "ix_project_branch_commits_tree_fingerprint",
        "project_branch_commits",
        ["tree_fingerprint"],
    )
    op.create_index(
        "ix_project_branch_commits_parent_commit_id",
        "project_branch_commits",
        ["parent_commit_id"],
    )

    op.create_table(
        "project_branch_commit_entries",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("commit_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("environment_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("resource_kind", sa.String(length=64), nullable=False),
        sa.Column("resource_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("display_name", sa.String(length=512), nullable=False),
        sa.Column("change_type", sa.String(length=32), nullable=False),
        sa.Column("fingerprint", sa.String(length=64), nullable=False),
        sa.Column(
            "details",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["commit_id"], ["project_branch_commits.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["environment_id"],
            ["simulation_environments.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "commit_id",
            "resource_kind",
            "resource_id",
            name="uq_project_branch_commit_entry_resource",
        ),
    )
    op.create_index(
        "ix_project_branch_commit_entries_commit",
        "project_branch_commit_entries",
        ["commit_id", "resource_kind"],
    )
    op.create_index(
        "ix_project_branch_commit_entries_project_id",
        "project_branch_commit_entries",
        ["project_id"],
    )
    op.create_index(
        "ix_project_branch_commit_entries_environment_id",
        "project_branch_commit_entries",
        ["environment_id"],
    )
    op.create_index(
        "ix_project_branch_commit_entries_resource_id",
        "project_branch_commit_entries",
        ["resource_id"],
    )


def downgrade() -> None:
    op.drop_table("project_branch_commit_entries")
    op.drop_table("project_branch_commits")

    op.drop_constraint(
        "fk_conversation_agent_goals_simulation_environment",
        "conversation_agent_goals",
        type_="foreignkey",
    )

    op.drop_constraint(
        "uq_ontology_type_embeddings_scope",
        "ontology_type_embeddings",
        type_="unique",
    )
    op.create_unique_constraint(
        "uq_ontology_type_embeddings_scope",
        "ontology_type_embeddings",
        ["tenant_id", "project_id", "kind", "type_name", "model_version"],
        postgresql_nulls_not_distinct=True,
    )
    op.drop_index(
        "uq_entity_resolution_checkpoint_input",
        table_name="entity_resolution_checkpoints",
    )
    op.create_index(
        "uq_entity_resolution_checkpoint_input",
        "entity_resolution_checkpoints",
        ["tenant_id", "project_id", "checkpoint_kind", "input_digest"],
        unique=True,
        postgresql_nulls_not_distinct=True,
    )
    op.drop_index(
        "uq_entity_graph_revision_one_active",
        table_name="entity_graph_revisions",
    )
    op.create_index(
        "uq_entity_graph_revision_one_active",
        "entity_graph_revisions",
        ["tenant_id", "project_id"],
        unique=True,
        postgresql_where=sa.text("status = 'active'"),
        postgresql_nulls_not_distinct=True,
    )
    op.drop_constraint(
        "uq_entity_graph_revision_number",
        "entity_graph_revisions",
        type_="unique",
    )
    op.create_unique_constraint(
        "uq_entity_graph_revision_number",
        "entity_graph_revisions",
        ["tenant_id", "project_id", "revision_number"],
        postgresql_nulls_not_distinct=True,
    )
    op.drop_index(
        "uq_entity_resolution_decision_pair",
        table_name="entity_resolution_decisions",
    )
    op.create_index(
        "uq_entity_resolution_decision_pair",
        "entity_resolution_decisions",
        ["tenant_id", "project_id", "entity_type_name", "pair_key"],
        unique=True,
        postgresql_nulls_not_distinct=True,
    )
    op.drop_index(
        "uq_entity_resolution_runs_one_active_root_per_contract",
        table_name="entity_resolution_runs",
    )
    op.create_index(
        "uq_entity_resolution_runs_one_active_root_per_contract",
        "entity_resolution_runs",
        ["project_id", "contract_id"],
        unique=True,
        postgresql_where=sa.text(
            "status IN ('queued', 'running', 'cancelling') "
            "AND engine <> 'graph_repair' "
            "AND (metadata_json #>> '{resolution_cycle,cycle_run_id}') IS NULL"
        ),
    )
    op.drop_constraint(
        "uq_entity_resolution_contract_version",
        "entity_resolution_contracts",
        type_="unique",
    )
    op.create_unique_constraint(
        "uq_entity_resolution_contract_version",
        "entity_resolution_contracts",
        ["tenant_id", "project_id", "entity_type_name", "version"],
        postgresql_nulls_not_distinct=True,
    )
    op.drop_index(
        "ix_entity_identifier_claims_test_run_id",
        table_name="entity_identifier_claims",
    )
    op.drop_constraint(
        "fk_entity_identifier_claims_test_run",
        "entity_identifier_claims",
        type_="foreignkey",
    )
    op.drop_column("entity_identifier_claims", "test_run_id")
    op.drop_index("ix_entity_embeddings_scope", table_name="entity_embeddings")
    op.create_index(
        "ix_entity_embeddings_scope",
        "entity_embeddings",
        ["tenant_id", "project_id", "entity_type_name", "model_version"],
    )
    op.drop_constraint(
        "uq_entity_embeddings_entity_model",
        "entity_embeddings",
        type_="unique",
    )
    op.create_unique_constraint(
        "uq_entity_embeddings_entity_model",
        "entity_embeddings",
        ["entity_id", "model_version"],
    )
    op.drop_index("ix_entity_embeddings_test_run_id", table_name="entity_embeddings")
    op.drop_constraint(
        "fk_entity_embeddings_test_run",
        "entity_embeddings",
        type_="foreignkey",
    )
    op.drop_column("entity_embeddings", "test_run_id")

    op.drop_index(
        "ix_project_branch_changes_environment",
        table_name="project_branch_changes",
    )
    op.add_column(
        "project_branch_changes",
        sa.Column(
            "disposition",
            sa.String(length=32),
            nullable=False,
            server_default="final",
        ),
    )
    op.create_check_constraint(
        "ck_project_branch_change_disposition",
        "project_branch_changes",
        "disposition IN ('final','intermediate','excluded')",
    )
    op.create_index(
        "ix_project_branch_changes_environment",
        "project_branch_changes",
        ["environment_id", "disposition", "updated_at"],
    )
    op.drop_constraint(
        "fk_project_branch_changes_staged_by",
        "project_branch_changes",
        type_="foreignkey",
    )
    for column in (
        "staged_by",
        "staged_at",
        "committed_fingerprint",
        "staged_fingerprint",
        "staged",
    ):
        op.drop_column("project_branch_changes", column)

    op.drop_constraint(
        "ck_simulation_environment_status",
        "simulation_environments",
        type_="check",
    )
    op.create_check_constraint(
        "ck_simulation_environment_status",
        "simulation_environments",
        "status IN ('active','proposed','merging','merged','discarding','discarded','archived')",
    )

    op.drop_index(
        "uq_transform_approval_one_pending",
        table_name="transform_approval_proposals",
    )
    op.create_index(
        "uq_transform_approval_one_pending",
        "transform_approval_proposals",
        ["transform_id"],
        unique=True,
        postgresql_where=sa.text("status = 'pending'"),
    )
    op.drop_constraint(
        "uq_transform_project_name",
        "transforms",
        type_="unique",
    )
    op.create_unique_constraint(
        "uq_transform_project_name",
        "transforms",
        ["tenant_id", "project_id", "display_name"],
        postgresql_nulls_not_distinct=True,
    )
    op.drop_constraint(
        "uq_web_corpora_scope_name",
        "web_corpora",
        type_="unique",
    )
    op.create_unique_constraint(
        "uq_web_corpora_scope_name",
        "web_corpora",
        ["tenant_id", "project_id", "name"],
        postgresql_nulls_not_distinct=True,
    )
    op.drop_constraint(
        "uq_managed_pipeline_run_key",
        "managed_pipeline_runs",
        type_="unique",
    )
    op.create_unique_constraint(
        "uq_managed_pipeline_run_key",
        "managed_pipeline_runs",
        ["tenant_id", "project_id", "run_key"],
    )
    op.drop_constraint(
        "uq_collab_document_asset_key",
        "collab_documents",
        type_="unique",
    )
    op.create_unique_constraint(
        "uq_collab_document_asset_key",
        "collab_documents",
        ["project_id", "asset_kind", "asset_id", "doc_key"],
    )
    op.drop_index(
        "ux_asset_unit_provenance_current_key",
        table_name="asset_unit_provenance",
    )
    op.create_index(
        "ux_asset_unit_provenance_current_key",
        "asset_unit_provenance",
        ["tenant_id", "asset_kind", "asset_id", "unit_key"],
        unique=True,
    )
    op.drop_constraint(
        "uq_asset_edge_endpoints_type",
        "asset_edges",
        type_="unique",
    )
    op.create_unique_constraint(
        "uq_asset_edge_endpoints_type",
        "asset_edges",
        [
            "tenant_id",
            "upstream_kind",
            "upstream_id",
            "downstream_kind",
            "downstream_id",
            "edge_type",
            "locator",
            "downstream_locator",
        ],
        postgresql_nulls_not_distinct=True,
    )

    for table in reversed(
        (
            "asset_materializations",
            "asset_edge_corrections",
            "workspace_snapshots",
            "transform_approval_proposals",
        )
    ):
        op.drop_index(f"ix_{table}_project_id", table_name=table)
        op.drop_constraint(
            f"fk_{table}_project_branch_scope",
            table,
            type_="foreignkey",
        )
        op.drop_column(table, "project_id")

    for table in reversed(_SCOPED_TABLES):
        op.drop_index(
            f"ix_{table}_simulation_environment_id",
            table_name=table,
        )
        op.drop_constraint(
            f"fk_{table}_simulation_environment",
            table,
            type_="foreignkey",
        )
        op.drop_column(table, "simulation_environment_id")
