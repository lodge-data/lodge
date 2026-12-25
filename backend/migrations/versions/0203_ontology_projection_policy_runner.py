"""ontology projection policy runner

Revision ID: 0203
Revises: 0202
Create Date: 2026-05-19 00:00:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0203"
down_revision: Union[str, None] = "0202"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "ontology_projection_policies",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("source_asset_kind", sa.String(length=64), nullable=True),
        sa.Column("source_asset_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "target_asset_key",
            sa.String(length=128),
            server_default="tabular_ontology",
            nullable=False,
        ),
        sa.Column("enabled", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("mode", sa.String(length=32), server_default="immediate", nullable=False),
        sa.Column(
            "checkpoint_asset_keys",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column(
            "stage_order",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column(
            "metadata_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("updated_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.CheckConstraint(
            "mode IN ("
            "'disabled',"
            "'immediate',"
            "'pipeline_deferred',"
            "'manual',"
            "'terminal_only',"
            "'explicit_checkpoint'"
            ")",
            name="ck_ontology_projection_policies_mode",
        ),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"]),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["updated_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "tenant_id",
            "project_id",
            "source_asset_kind",
            "source_asset_id",
            "target_asset_key",
            name="uq_ontology_projection_policy_scope",
            postgresql_nulls_not_distinct=True,
        ),
    )
    op.create_index(
        "ix_ontology_projection_policies_project_source",
        "ontology_projection_policies",
        ["tenant_id", "project_id", "source_asset_kind", "source_asset_id"],
    )
    op.create_index(
        "ix_ontology_projection_policies_target",
        "ontology_projection_policies",
        ["tenant_id", "target_asset_key", "enabled"],
    )
    op.create_index(
        op.f("ix_ontology_projection_policies_tenant_id"),
        "ontology_projection_policies",
        ["tenant_id"],
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_ontology_projection_policies_tenant_id"),
        table_name="ontology_projection_policies",
    )
    op.drop_index(
        "ix_ontology_projection_policies_target",
        table_name="ontology_projection_policies",
    )
    op.drop_index(
        "ix_ontology_projection_policies_project_source",
        table_name="ontology_projection_policies",
    )
    op.drop_table("ontology_projection_policies")
