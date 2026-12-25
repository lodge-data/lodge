"""ontology graph fact proposals

Revision ID: 0208
Revises: 0207
Create Date: 2026-05-19 00:00:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0208"
down_revision: Union[str, None] = "0207"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "ontology_graph_fact_proposals",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("proposal_key", sa.String(length=512), nullable=False),
        sa.Column("fact_kind", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("protected", sa.Boolean(), nullable=False),
        sa.Column("title", sa.String(length=256), nullable=False),
        sa.Column("rationale", sa.Text(), nullable=True),
        sa.Column(
            "proposed_payload",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "current_payload",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "accepted_payload",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "review_policy",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("source_asset_kind", sa.String(length=64), nullable=True),
        sa.Column("source_asset_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("source_materialization_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("source_locator", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("evidence_locator", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("evidence_summary", sa.Text(), nullable=True),
        sa.Column("projection_run_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("projector_id", sa.String(length=160), nullable=True),
        sa.Column("write_scope", sa.String(length=256), nullable=True),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("target_entity_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("from_entity_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("to_entity_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("relationship_type", sa.String(length=64), nullable=True),
        sa.Column("relationship_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("relationship_contribution_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("property_name", sa.String(length=256), nullable=True),
        sa.Column("proposed_value", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("current_value", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("proposed_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("decided_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("decided_at", sa.DateTime(), nullable=True),
        sa.Column("decision_note", sa.Text(), nullable=True),
        sa.Column("superseded_by_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.CheckConstraint(
            "fact_kind IN ('relationship','profile_fact')",
            name="ck_ontology_graph_fact_proposals_fact_kind",
        ),
        sa.CheckConstraint(
            "status IN ('proposed','accepted','rejected','superseded','manual_asserted')",
            name="ck_ontology_graph_fact_proposals_status",
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["source_materialization_id"],
            ["asset_materializations.id"],
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["projection_run_id"],
            ["ontology_projection_runs.id"],
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(["target_entity_id"], ["entities.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["from_entity_id"], ["entities.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["to_entity_id"], ["entities.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(
            ["relationship_id"],
            ["entity_relationships.id"],
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["relationship_contribution_id"],
            ["ontology_relationship_contributions.id"],
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(["proposed_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["decided_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(
            ["superseded_by_id"],
            ["ontology_graph_fact_proposals.id"],
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "uq_ontology_graph_fact_proposals_key",
        "ontology_graph_fact_proposals",
        ["tenant_id", "project_id", "proposal_key"],
        unique=True,
        postgresql_nulls_not_distinct=True,
    )
    op.create_index(
        "ix_ontology_graph_fact_proposals_status",
        "ontology_graph_fact_proposals",
        ["tenant_id", "project_id", "status", "created_at"],
    )
    op.create_index(
        "ix_ontology_graph_fact_proposals_target_entity",
        "ontology_graph_fact_proposals",
        ["tenant_id", "project_id", "target_entity_id"],
    )
    op.create_index(
        "ix_ontology_graph_fact_proposals_relationship_target",
        "ontology_graph_fact_proposals",
        ["tenant_id", "project_id", "from_entity_id", "to_entity_id", "relationship_type"],
    )
    op.create_index(
        "ix_ontology_graph_fact_proposals_relationship",
        "ontology_graph_fact_proposals",
        ["relationship_id"],
    )
    op.create_index(
        "ix_ontology_graph_fact_proposals_projection_run",
        "ontology_graph_fact_proposals",
        ["projection_run_id"],
    )
    op.create_index(
        "ix_ontology_graph_fact_proposals_source",
        "ontology_graph_fact_proposals",
        ["tenant_id", "source_asset_kind", "source_asset_id"],
    )
    op.create_index(
        op.f("ix_ontology_graph_fact_proposals_tenant_id"),
        "ontology_graph_fact_proposals",
        ["tenant_id"],
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_ontology_graph_fact_proposals_tenant_id"),
        table_name="ontology_graph_fact_proposals",
    )
    op.drop_index(
        "ix_ontology_graph_fact_proposals_source",
        table_name="ontology_graph_fact_proposals",
    )
    op.drop_index(
        "ix_ontology_graph_fact_proposals_projection_run",
        table_name="ontology_graph_fact_proposals",
    )
    op.drop_index(
        "ix_ontology_graph_fact_proposals_relationship",
        table_name="ontology_graph_fact_proposals",
    )
    op.drop_index(
        "ix_ontology_graph_fact_proposals_relationship_target",
        table_name="ontology_graph_fact_proposals",
    )
    op.drop_index(
        "ix_ontology_graph_fact_proposals_target_entity",
        table_name="ontology_graph_fact_proposals",
    )
    op.drop_index(
        "ix_ontology_graph_fact_proposals_status",
        table_name="ontology_graph_fact_proposals",
    )
    op.drop_index(
        "uq_ontology_graph_fact_proposals_key",
        table_name="ontology_graph_fact_proposals",
    )
    op.drop_table("ontology_graph_fact_proposals")
