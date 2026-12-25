"""ontology entity source contributions

Revision ID: 0204
Revises: 0203
Create Date: 2026-05-19 00:00:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0204"
down_revision: Union[str, None] = "0203"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "ontology_entity_contributions",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source_asset_kind", sa.String(length=64), nullable=False),
        sa.Column("source_asset_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source_locator", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("source_materialization_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("contribution_key", sa.String(length=512), nullable=False),
        sa.Column("extractor_id", sa.String(length=160), nullable=False),
        sa.Column("entity_type", sa.String(length=64), nullable=False),
        sa.Column("entity_name", sa.String(length=512), nullable=False),
        sa.Column(
            "entity_properties",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("evidence_text", sa.Text(), nullable=True),
        sa.Column("evidence_locator", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("canonical_entity_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("status", sa.String(length=32), server_default="extracted", nullable=False),
        sa.Column("projection_run_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("output_locator", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("projector_id", sa.String(length=160), nullable=True),
        sa.Column("write_scope", sa.String(length=256), nullable=True),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column(
            "review_status",
            sa.String(length=32),
            server_default="accepted",
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["canonical_entity_id"], ["entities.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["projection_run_id"],
            ["ontology_projection_runs.id"],
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["source_materialization_id"],
            ["asset_materializations.id"],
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
            name="uq_ontology_entity_contribution_scope",
            postgresql_nulls_not_distinct=True,
        ),
    )
    op.create_index(
        "ix_ontology_entity_contrib_source",
        "ontology_entity_contributions",
        ["tenant_id", "source_asset_kind", "source_asset_id"],
    )
    op.create_index(
        "ix_ontology_entity_contrib_entity",
        "ontology_entity_contributions",
        ["tenant_id", "canonical_entity_id"],
    )
    op.create_index(
        "ix_ontology_entity_contrib_run",
        "ontology_entity_contributions",
        ["projection_run_id"],
    )
    op.create_index(
        op.f("ix_ontology_entity_contributions_project_id"),
        "ontology_entity_contributions",
        ["project_id"],
    )
    op.create_index(
        op.f("ix_ontology_entity_contributions_source_asset_id"),
        "ontology_entity_contributions",
        ["source_asset_id"],
    )
    op.create_index(
        op.f("ix_ontology_entity_contributions_source_asset_kind"),
        "ontology_entity_contributions",
        ["source_asset_kind"],
    )
    op.create_index(
        op.f("ix_ontology_entity_contributions_tenant_id"),
        "ontology_entity_contributions",
        ["tenant_id"],
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_ontology_entity_contributions_tenant_id"),
        table_name="ontology_entity_contributions",
    )
    op.drop_index(
        op.f("ix_ontology_entity_contributions_source_asset_kind"),
        table_name="ontology_entity_contributions",
    )
    op.drop_index(
        op.f("ix_ontology_entity_contributions_source_asset_id"),
        table_name="ontology_entity_contributions",
    )
    op.drop_index(
        op.f("ix_ontology_entity_contributions_project_id"),
        table_name="ontology_entity_contributions",
    )
    op.drop_index("ix_ontology_entity_contrib_run", table_name="ontology_entity_contributions")
    op.drop_index("ix_ontology_entity_contrib_entity", table_name="ontology_entity_contributions")
    op.drop_index("ix_ontology_entity_contrib_source", table_name="ontology_entity_contributions")
    op.drop_table("ontology_entity_contributions")
