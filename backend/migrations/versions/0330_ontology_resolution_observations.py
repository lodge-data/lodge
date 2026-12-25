"""Add ontology raw observations and source watchers.

Revision ID: 0330
Revises: 0329
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0330"
down_revision = "0329"
branch_labels = None
depends_on = None


def _uuid_column(name: str, *, nullable: bool = True) -> sa.Column:
    return sa.Column(name, postgresql.UUID(as_uuid=True), nullable=nullable)


def upgrade() -> None:
    op.create_table(
        "ontology_raw_observations",
        _uuid_column("id", nullable=False),
        _uuid_column("tenant_id"),
        _uuid_column("project_id", nullable=False),
        sa.Column("observation_kind", sa.String(length=64), nullable=False),
        sa.Column("raw_name", sa.String(length=512), nullable=False),
        sa.Column("normalized_name", sa.String(length=512), nullable=False),
        sa.Column("raw_value", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("value_type", sa.String(length=64), nullable=True),
        sa.Column("context", sa.Text(), server_default="", nullable=False),
        sa.Column("table_path", sa.String(length=512), nullable=True),
        sa.Column(
            "nearby_labels",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column("entity_type_name", sa.String(length=64), nullable=True),
        sa.Column("from_entity_type", sa.String(length=64), nullable=True),
        sa.Column("to_entity_type", sa.String(length=64), nullable=True),
        sa.Column("source_asset_kind", sa.String(length=64), nullable=False),
        _uuid_column("source_asset_id", nullable=False),
        sa.Column("source_locator", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        _uuid_column("source_materialization_id"),
        _uuid_column("materialization_run_id"),
        _uuid_column("projection_run_id"),
        sa.Column("canonical_target_kind", sa.String(length=64), nullable=True),
        sa.Column("canonical_entity_type", sa.String(length=64), nullable=True),
        sa.Column("canonical_property_name", sa.String(length=128), nullable=True),
        sa.Column("canonical_relationship_type", sa.String(length=64), nullable=True),
        sa.Column("resolution_status", sa.String(length=32), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column(
            "candidate_summary",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column("cluster_key", sa.String(length=128), nullable=True),
        sa.Column(
            "extractor",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["source_materialization_id"], ["asset_materializations.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["materialization_run_id"],
            ["tabular_ontology_materialization_runs.id"],
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["projection_run_id"], ["ontology_projection_runs.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_ontology_raw_obs_project_kind_status",
        "ontology_raw_observations",
        ["tenant_id", "project_id", "observation_kind", "resolution_status"],
    )
    op.create_index(
        "ix_ontology_raw_obs_project_normalized",
        "ontology_raw_observations",
        ["tenant_id", "project_id", "observation_kind", "normalized_name"],
    )
    op.create_index(
        "ix_ontology_raw_obs_source",
        "ontology_raw_observations",
        ["tenant_id", "source_asset_kind", "source_asset_id"],
    )
    op.create_index(
        "ix_ontology_raw_obs_cluster",
        "ontology_raw_observations",
        ["project_id", "cluster_key"],
    )

    op.create_table(
        "ontology_source_watchers",
        _uuid_column("id", nullable=False),
        _uuid_column("tenant_id"),
        _uuid_column("project_id", nullable=False),
        sa.Column("watch_key", sa.String(length=64), nullable=False),
        _uuid_column("observation_id"),
        sa.Column("source_asset_kind", sa.String(length=64), nullable=False),
        _uuid_column("source_asset_id", nullable=False),
        sa.Column("source_locator", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("source_locator_fingerprint", sa.String(length=64), nullable=False),
        _uuid_column("source_materialization_id"),
        _uuid_column("materialization_run_id"),
        sa.Column("target_kind", sa.String(length=64), nullable=False),
        _uuid_column("target_entity_id"),
        _uuid_column("target_relationship_id"),
        sa.Column("target_entity_type", sa.String(length=64), nullable=True),
        sa.Column("target_property_name", sa.String(length=128), nullable=True),
        sa.Column("target_relationship_type", sa.String(length=64), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        _uuid_column("last_source_transaction_id"),
        sa.Column("last_checked_at", sa.DateTime(), nullable=True),
        sa.Column("last_refreshed_at", sa.DateTime(), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("refresh_reason", sa.String(length=256), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["observation_id"], ["ontology_raw_observations.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["source_materialization_id"], ["asset_materializations.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["materialization_run_id"],
            ["tabular_ontology_materialization_runs.id"],
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["last_source_transaction_id"], ["data_table_transactions.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "tenant_id",
            "project_id",
            "watch_key",
            name="uq_ontology_source_watcher_scope",
            postgresql_nulls_not_distinct=True,
        ),
    )
    op.create_index(
        "ix_ontology_source_watchers_source",
        "ontology_source_watchers",
        ["tenant_id", "source_asset_kind", "source_asset_id"],
    )
    op.create_index(
        "ix_ontology_source_watchers_project_status",
        "ontology_source_watchers",
        ["tenant_id", "project_id", "status"],
    )
    op.create_index(
        "ix_ontology_source_watchers_observation",
        "ontology_source_watchers",
        ["observation_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_ontology_source_watchers_observation", table_name="ontology_source_watchers")
    op.drop_index(
        "ix_ontology_source_watchers_project_status",
        table_name="ontology_source_watchers",
    )
    op.drop_index("ix_ontology_source_watchers_source", table_name="ontology_source_watchers")
    op.drop_table("ontology_source_watchers")
    op.drop_index("ix_ontology_raw_obs_cluster", table_name="ontology_raw_observations")
    op.drop_index("ix_ontology_raw_obs_source", table_name="ontology_raw_observations")
    op.drop_index("ix_ontology_raw_obs_project_normalized", table_name="ontology_raw_observations")
    op.drop_index("ix_ontology_raw_obs_project_kind_status", table_name="ontology_raw_observations")
    op.drop_table("ontology_raw_observations")
