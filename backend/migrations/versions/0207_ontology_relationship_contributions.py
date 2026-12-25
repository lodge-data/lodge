"""ontology relationship contributions

Revision ID: 0207
Revises: 0206
Create Date: 2026-05-19 00:00:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0207"
down_revision: Union[str, None] = "0206"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "ontology_relationship_contributions",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source_asset_kind", sa.String(length=64), nullable=False),
        sa.Column("source_asset_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source_locator", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column(
            "source_materialization_id",
            postgresql.UUID(as_uuid=True),
            nullable=True,
        ),
        sa.Column("contribution_key", sa.String(length=512), nullable=False),
        sa.Column("relationship_type", sa.String(length=64), nullable=False),
        sa.Column(
            "relationship_properties",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("evidence_locator", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("evidence_summary", sa.Text(), nullable=True),
        sa.Column("from_entity_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("to_entity_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("relationship_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("status", sa.String(length=32), server_default="active", nullable=False),
        sa.Column("projection_run_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("output_locator", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("projector_id", sa.String(length=160), nullable=True),
        sa.Column("write_scope", sa.String(length=256), nullable=True),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("review_status", sa.String(length=32), server_default="accepted", nullable=False),
        sa.ForeignKeyConstraint(
            ["from_entity_id"],
            ["entities.id"],
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["projection_run_id"],
            ["ontology_projection_runs.id"],
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["relationship_id"],
            ["entity_relationships.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["source_materialization_id"],
            ["asset_materializations.id"],
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["to_entity_id"],
            ["entities.id"],
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "tenant_id",
            "project_id",
            "source_asset_kind",
            "source_asset_id",
            "write_scope",
            "contribution_key",
            name="uq_ontology_relationship_contribution_scope",
            postgresql_nulls_not_distinct=True,
        ),
    )
    op.create_index(
        "ix_ontology_relationship_contrib_source",
        "ontology_relationship_contributions",
        ["tenant_id", "source_asset_kind", "source_asset_id"],
    )
    op.create_index(
        "ix_ontology_relationship_contrib_relationship",
        "ontology_relationship_contributions",
        ["tenant_id", "relationship_id"],
    )
    op.create_index(
        "ix_ontology_relationship_contrib_endpoints",
        "ontology_relationship_contributions",
        ["tenant_id", "from_entity_id", "to_entity_id"],
    )
    op.create_index(
        "ix_ontology_relationship_contrib_run",
        "ontology_relationship_contributions",
        ["projection_run_id"],
    )
    op.create_index(
        "ix_ontology_relationship_contrib_scope",
        "ontology_relationship_contributions",
        ["tenant_id", "projector_id", "write_scope"],
    )
    op.create_index(
        op.f("ix_ontology_relationship_contributions_tenant_id"),
        "ontology_relationship_contributions",
        ["tenant_id"],
    )
    op.create_index(
        op.f("ix_ontology_relationship_contributions_project_id"),
        "ontology_relationship_contributions",
        ["project_id"],
    )
    op.create_index(
        op.f("ix_ontology_relationship_contributions_source_asset_kind"),
        "ontology_relationship_contributions",
        ["source_asset_kind"],
    )
    op.create_index(
        op.f("ix_ontology_relationship_contributions_source_asset_id"),
        "ontology_relationship_contributions",
        ["source_asset_id"],
    )
    op.create_index(
        op.f("ix_ontology_relationship_contributions_from_entity_id"),
        "ontology_relationship_contributions",
        ["from_entity_id"],
    )
    op.create_index(
        op.f("ix_ontology_relationship_contributions_to_entity_id"),
        "ontology_relationship_contributions",
        ["to_entity_id"],
    )
    op.create_index(
        op.f("ix_ontology_relationship_contributions_relationship_id"),
        "ontology_relationship_contributions",
        ["relationship_id"],
    )
    op.create_index(
        op.f("ix_ontology_relationship_contributions_projection_run_id"),
        "ontology_relationship_contributions",
        ["projection_run_id"],
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_ontology_relationship_contributions_projection_run_id"),
        table_name="ontology_relationship_contributions",
    )
    op.drop_index(
        op.f("ix_ontology_relationship_contributions_relationship_id"),
        table_name="ontology_relationship_contributions",
    )
    op.drop_index(
        op.f("ix_ontology_relationship_contributions_to_entity_id"),
        table_name="ontology_relationship_contributions",
    )
    op.drop_index(
        op.f("ix_ontology_relationship_contributions_from_entity_id"),
        table_name="ontology_relationship_contributions",
    )
    op.drop_index(
        op.f("ix_ontology_relationship_contributions_source_asset_id"),
        table_name="ontology_relationship_contributions",
    )
    op.drop_index(
        op.f("ix_ontology_relationship_contributions_source_asset_kind"),
        table_name="ontology_relationship_contributions",
    )
    op.drop_index(
        op.f("ix_ontology_relationship_contributions_project_id"),
        table_name="ontology_relationship_contributions",
    )
    op.drop_index(
        op.f("ix_ontology_relationship_contributions_tenant_id"),
        table_name="ontology_relationship_contributions",
    )
    op.drop_index(
        "ix_ontology_relationship_contrib_scope",
        table_name="ontology_relationship_contributions",
    )
    op.drop_index(
        "ix_ontology_relationship_contrib_run",
        table_name="ontology_relationship_contributions",
    )
    op.drop_index(
        "ix_ontology_relationship_contrib_endpoints",
        table_name="ontology_relationship_contributions",
    )
    op.drop_index(
        "ix_ontology_relationship_contrib_relationship",
        table_name="ontology_relationship_contributions",
    )
    op.drop_index(
        "ix_ontology_relationship_contrib_source",
        table_name="ontology_relationship_contributions",
    )
    op.drop_table("ontology_relationship_contributions")
