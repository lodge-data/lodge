"""Add governed tabular ontology mapping tables.

Revision ID: 0173
Revises: 0172
Create Date: 2026-05-06 10:00:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0173"
down_revision: Union[str, None] = "0172"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "tabular_ontology_profiles",
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("datatable_id", sa.Uuid(), nullable=False),
        sa.Column("source_transaction_id", sa.Uuid(), nullable=True),
        sa.Column("schema_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("profile_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("row_count", sa.Integer(), nullable=False),
        sa.Column(
            "column_profiles",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column(
            "candidate_keys",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column(
            "candidate_relationships",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column(
            "glossary_matches",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column(
            "warnings", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False
        ),
        sa.Column("captured_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["datatable_id"], ["data_tables.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["source_transaction_id"], ["data_table_transactions.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_tabular_ontology_profiles_project", "tabular_ontology_profiles", ["project_id"]
    )
    op.create_index(
        "ix_tabular_ontology_profiles_datatable",
        "tabular_ontology_profiles",
        ["datatable_id", "captured_at"],
    )
    op.create_index(
        "ix_tabular_ontology_profiles_tenant", "tabular_ontology_profiles", ["tenant_id"]
    )
    op.create_index(
        "ix_tabular_ontology_profiles_schema_fingerprint",
        "tabular_ontology_profiles",
        ["schema_fingerprint"],
    )
    op.create_index(
        "ix_tabular_ontology_profiles_profile_fingerprint",
        "tabular_ontology_profiles",
        ["profile_fingerprint"],
    )
    op.create_index(
        "ix_tabular_ontology_profiles_captured_at", "tabular_ontology_profiles", ["captured_at"]
    )

    op.create_table(
        "tabular_ontology_proposals",
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("datatable_id", sa.Uuid(), nullable=False),
        sa.Column("profile_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("title", sa.String(length=256), nullable=False),
        sa.Column("proposal", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("mapping_config", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column(
            "warnings", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False
        ),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"]),
        sa.ForeignKeyConstraint(["datatable_id"], ["data_tables.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["profile_id"], ["tabular_ontology_profiles.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_tabular_ontology_proposals_project", "tabular_ontology_proposals", ["project_id"]
    )
    op.create_index(
        "ix_tabular_ontology_proposals_datatable", "tabular_ontology_proposals", ["datatable_id"]
    )
    op.create_index(
        "ix_tabular_ontology_proposals_profile", "tabular_ontology_proposals", ["profile_id"]
    )
    op.create_index(
        "ix_tabular_ontology_proposals_status", "tabular_ontology_proposals", ["status"]
    )

    op.create_table(
        "tabular_ontology_mappings",
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("datatable_id", sa.Uuid(), nullable=False),
        sa.Column("proposal_id", sa.Uuid(), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=256), nullable=False),
        sa.Column("schema_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("mapping_config", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("approved_by", sa.Uuid(), nullable=True),
        sa.Column("approved_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["approved_by"], ["users.id"]),
        sa.ForeignKeyConstraint(["datatable_id"], ["data_tables.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["proposal_id"], ["tabular_ontology_proposals.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "tenant_id", "datatable_id", "version", name="uq_tabular_ontology_mapping_table_version"
        ),
    )
    op.create_index(
        "ix_tabular_ontology_mappings_project", "tabular_ontology_mappings", ["project_id"]
    )
    op.create_index(
        "ix_tabular_ontology_mappings_datatable", "tabular_ontology_mappings", ["datatable_id"]
    )
    op.create_index("ix_tabular_ontology_mappings_status", "tabular_ontology_mappings", ["status"])
    op.create_index(
        "ix_tabular_ontology_mappings_schema_fingerprint",
        "tabular_ontology_mappings",
        ["schema_fingerprint"],
    )
    op.create_index(
        "ix_tabular_ontology_mappings_approved_at", "tabular_ontology_mappings", ["approved_at"]
    )

    op.create_table(
        "tabular_ontology_materialization_runs",
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("datatable_id", sa.Uuid(), nullable=False),
        sa.Column("mapping_id", sa.Uuid(), nullable=False),
        sa.Column("source_transaction_id", sa.Uuid(), nullable=True),
        sa.Column("schema_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("started_at", sa.DateTime(), nullable=False),
        sa.Column("completed_at", sa.DateTime(), nullable=True),
        sa.Column("actor_id", sa.Uuid(), nullable=True),
        sa.Column("row_count", sa.Integer(), nullable=False),
        sa.Column("entity_count", sa.Integer(), nullable=False),
        sa.Column("relationship_count", sa.Integer(), nullable=False),
        sa.Column("failed_row_count", sa.Integer(), nullable=False),
        sa.Column(
            "failures", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False
        ),
        sa.ForeignKeyConstraint(["actor_id"], ["users.id"]),
        sa.ForeignKeyConstraint(["datatable_id"], ["data_tables.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["mapping_id"], ["tabular_ontology_mappings.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["source_transaction_id"], ["data_table_transactions.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_tabular_ontology_runs_mapping",
        "tabular_ontology_materialization_runs",
        ["mapping_id", "started_at"],
    )
    op.create_index(
        "ix_tabular_ontology_runs_datatable",
        "tabular_ontology_materialization_runs",
        ["datatable_id", "started_at"],
    )
    op.create_index(
        "ix_tabular_ontology_runs_project", "tabular_ontology_materialization_runs", ["project_id"]
    )
    op.create_index(
        "ix_tabular_ontology_materialization_runs_status",
        "tabular_ontology_materialization_runs",
        ["status"],
    )
    op.create_index(
        "ix_tabular_ontology_materialization_runs_started_at",
        "tabular_ontology_materialization_runs",
        ["started_at"],
    )
    op.create_index(
        "ix_tabular_ontology_materialization_runs_completed_at",
        "tabular_ontology_materialization_runs",
        ["completed_at"],
    )

    op.create_table(
        "entity_tabular_contributions",
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("datatable_id", sa.Uuid(), nullable=False),
        sa.Column("mapping_id", sa.Uuid(), nullable=False),
        sa.Column("materialization_run_id", sa.Uuid(), nullable=False),
        sa.Column("entity_id", sa.Uuid(), nullable=True),
        sa.Column("relationship_id", sa.Uuid(), nullable=True),
        sa.Column("source_transaction_id", sa.Uuid(), nullable=True),
        sa.Column("row_key", sa.String(length=128), nullable=False),
        sa.Column("relationship_key", sa.String(length=128), nullable=True),
        sa.Column("source_columns", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("identity_values", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(["datatable_id"], ["data_tables.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["entity_id"], ["entities.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["mapping_id"], ["tabular_ontology_mappings.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["materialization_run_id"],
            ["tabular_ontology_materialization_runs.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["relationship_id"], ["entity_relationships.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["source_transaction_id"], ["data_table_transactions.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_entity_tabular_contrib_row",
        "entity_tabular_contributions",
        ["tenant_id", "mapping_id", "row_key"],
    )
    op.create_index(
        "ix_entity_tabular_contrib_entity", "entity_tabular_contributions", ["entity_id"]
    )
    op.create_index(
        "ix_entity_tabular_contrib_relationship",
        "entity_tabular_contributions",
        ["relationship_id"],
    )
    op.create_index(
        "ix_entity_tabular_contrib_datatable", "entity_tabular_contributions", ["datatable_id"]
    )


def downgrade() -> None:
    op.drop_table("entity_tabular_contributions")
    op.drop_table("tabular_ontology_materialization_runs")
    op.drop_table("tabular_ontology_mappings")
    op.drop_table("tabular_ontology_proposals")
    op.drop_table("tabular_ontology_profiles")
