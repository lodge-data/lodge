"""ontology projection envelope

Revision ID: 0202
Revises: 0201
Create Date: 2026-05-19 00:00:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0202"
down_revision: Union[str, None] = "0201"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


_GRAPH_CONTEXT_TABLES: tuple[str, ...] = (
    "entities",
    "entity_relationships",
    "entity_document_contributions",
    "entity_tabular_contributions",
)


def upgrade() -> None:
    op.create_table(
        "ontology_projection_runs",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source_asset_kind", sa.String(length=64), nullable=False),
        sa.Column("source_asset_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source_materialization_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("source_locator", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("policy_id", sa.String(length=128), nullable=True),
        sa.Column("trigger_kind", sa.String(length=64), nullable=False),
        sa.Column("projector_id", sa.String(length=160), nullable=False),
        sa.Column("write_scope", sa.String(length=256), nullable=False),
        sa.Column("actor_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column(
            "stage_statuses",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("started_at", sa.DateTime(), nullable=False),
        sa.Column("completed_at", sa.DateTime(), nullable=True),
        sa.Column("failure_summary", sa.Text(), nullable=True),
        sa.Column(
            "metadata_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["actor_id"], ["users.id"]),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["source_materialization_id"],
            ["asset_materializations.id"],
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_ontology_projection_runs_project",
        "ontology_projection_runs",
        ["project_id", "started_at"],
    )
    op.create_index(
        "ix_ontology_projection_runs_source",
        "ontology_projection_runs",
        ["tenant_id", "source_asset_kind", "source_asset_id", "started_at"],
    )
    op.create_index(
        "ix_ontology_projection_runs_status",
        "ontology_projection_runs",
        ["status"],
    )
    op.create_index(
        "ix_ontology_projection_runs_projector",
        "ontology_projection_runs",
        ["projector_id"],
    )
    op.create_index(
        op.f("ix_ontology_projection_runs_tenant_id"),
        "ontology_projection_runs",
        ["tenant_id"],
    )

    for table_name in _GRAPH_CONTEXT_TABLES:
        _add_graph_context_columns(table_name)

    op.add_column(
        "ontology_property_provenance",
        sa.Column("projection_run_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.add_column(
        "ontology_property_provenance",
        sa.Column("projector_id", sa.String(length=160), nullable=True),
    )
    op.add_column(
        "ontology_property_provenance",
        sa.Column("write_scope", sa.String(length=256), nullable=True),
    )
    op.add_column(
        "ontology_property_provenance",
        sa.Column(
            "review_status",
            sa.String(length=32),
            server_default="accepted",
            nullable=False,
        ),
    )
    op.create_foreign_key(
        "ontology_property_provenance_projection_run_id_fkey",
        "ontology_property_provenance",
        "ontology_projection_runs",
        ["projection_run_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "ix_ontology_property_prov_projection_run",
        "ontology_property_provenance",
        ["projection_run_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_ontology_property_prov_projection_run",
        table_name="ontology_property_provenance",
    )
    op.drop_constraint(
        "ontology_property_provenance_projection_run_id_fkey",
        "ontology_property_provenance",
        type_="foreignkey",
    )
    op.drop_column("ontology_property_provenance", "review_status")
    op.drop_column("ontology_property_provenance", "write_scope")
    op.drop_column("ontology_property_provenance", "projector_id")
    op.drop_column("ontology_property_provenance", "projection_run_id")

    for table_name in reversed(_GRAPH_CONTEXT_TABLES):
        _drop_graph_context_columns(table_name)

    op.drop_index(
        op.f("ix_ontology_projection_runs_tenant_id"),
        table_name="ontology_projection_runs",
    )
    op.drop_index("ix_ontology_projection_runs_projector", table_name="ontology_projection_runs")
    op.drop_index("ix_ontology_projection_runs_status", table_name="ontology_projection_runs")
    op.drop_index("ix_ontology_projection_runs_source", table_name="ontology_projection_runs")
    op.drop_index("ix_ontology_projection_runs_project", table_name="ontology_projection_runs")
    op.drop_table("ontology_projection_runs")


def _add_graph_context_columns(table_name: str) -> None:
    op.add_column(
        table_name,
        sa.Column("projection_run_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.add_column(table_name, sa.Column("source_asset_kind", sa.String(length=64), nullable=True))
    op.add_column(
        table_name,
        sa.Column("source_asset_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.add_column(
        table_name,
        sa.Column("source_materialization_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.add_column(
        table_name,
        sa.Column("source_locator", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column(
        table_name,
        sa.Column("output_locator", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column(table_name, sa.Column("projector_id", sa.String(length=160), nullable=True))
    op.add_column(table_name, sa.Column("write_scope", sa.String(length=256), nullable=True))
    op.add_column(table_name, sa.Column("confidence", sa.Float(), nullable=True))
    op.add_column(
        table_name,
        sa.Column(
            "review_status",
            sa.String(length=32),
            server_default="accepted",
            nullable=False,
        ),
    )
    op.create_foreign_key(
        f"{table_name}_projection_run_id_fkey",
        table_name,
        "ontology_projection_runs",
        ["projection_run_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        f"{table_name}_source_materialization_id_fkey",
        table_name,
        "asset_materializations",
        ["source_materialization_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        f"ix_{table_name}_projection_run_id",
        table_name,
        ["projection_run_id"],
    )


def _drop_graph_context_columns(table_name: str) -> None:
    op.drop_index(
        f"ix_{table_name}_projection_run_id",
        table_name=table_name,
    )
    op.drop_constraint(
        f"{table_name}_source_materialization_id_fkey",
        table_name,
        type_="foreignkey",
    )
    op.drop_constraint(f"{table_name}_projection_run_id_fkey", table_name, type_="foreignkey")
    op.drop_column(table_name, "review_status")
    op.drop_column(table_name, "confidence")
    op.drop_column(table_name, "write_scope")
    op.drop_column(table_name, "projector_id")
    op.drop_column(table_name, "output_locator")
    op.drop_column(table_name, "source_locator")
    op.drop_column(table_name, "source_materialization_id")
    op.drop_column(table_name, "source_asset_id")
    op.drop_column(table_name, "source_asset_kind")
    op.drop_column(table_name, "projection_run_id")
