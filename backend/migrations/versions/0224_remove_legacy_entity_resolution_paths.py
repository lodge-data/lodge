"""remove legacy entity-resolution rules and policies

Revision ID: 0224
Revises: 0223
Create Date: 2026-05-29 00:00:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0224"
down_revision: Union[str, None] = "0223"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_index("ix_entity_resolution_decision_rule", table_name="entity_resolution_decisions")
    op.drop_constraint(
        "entity_resolution_decisions_rule_id_fkey",
        "entity_resolution_decisions",
        type_="foreignkey",
    )
    op.drop_column("entity_resolution_decisions", "rule_id")
    op.alter_column(
        "entity_resolution_decisions",
        "rule_kind",
        new_column_name="source_kind",
        existing_type=sa.String(length=32),
        existing_nullable=False,
    )
    op.alter_column(
        "entity_resolution_decisions",
        "source_kind",
        type_=sa.String(length=64),
        existing_type=sa.String(length=32),
        existing_nullable=False,
    )
    op.alter_column(
        "entity_resolution_decisions",
        "matched_property",
        new_column_name="evidence_label",
        existing_type=sa.String(length=64),
        existing_nullable=False,
    )
    op.alter_column(
        "entity_resolution_decisions",
        "evidence_label",
        type_=sa.String(length=128),
        existing_type=sa.String(length=64),
        existing_nullable=False,
    )
    op.alter_column(
        "entity_resolution_decisions",
        "matched_value",
        new_column_name="evidence_value",
        existing_type=sa.String(length=1024),
        existing_nullable=False,
    )
    op.alter_column(
        "entity_resolution_decisions",
        "evidence_value",
        type_=sa.String(length=2048),
        existing_type=sa.String(length=1024),
        existing_nullable=False,
    )
    op.create_index(
        "ix_entity_resolution_decision_source_kind",
        "entity_resolution_decisions",
        ["source_kind"],
    )

    op.drop_table("entity_resolution_policies")
    op.drop_table("entity_resolution_rules")


def downgrade() -> None:
    op.create_table(
        "entity_resolution_rules",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("entity_type_name", sa.String(length=64), nullable=False),
        sa.Column("rule_kind", sa.String(length=32), nullable=False),
        sa.Column("match_property", sa.String(length=64), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.CheckConstraint(
            "rule_kind IN ('exact','normalized')",
            name="ck_entity_resolution_rule_kind",
        ),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_entity_resolution_tenant_type",
        "entity_resolution_rules",
        ["tenant_id", "project_id", "entity_type_name"],
    )
    op.create_index(
        "uq_entity_resolution_scope",
        "entity_resolution_rules",
        ["tenant_id", "project_id", "entity_type_name", "rule_kind", "match_property"],
        unique=True,
        postgresql_nulls_not_distinct=True,
    )

    op.create_table(
        "entity_resolution_policies",
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("source_asset_kind", sa.String(length=64), nullable=True),
        sa.Column("source_asset_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("entity_type_name", sa.String(length=64), nullable=False),
        sa.Column("mode", sa.String(length=32), nullable=False, server_default="deterministic"),
        sa.Column(
            "rule_ids",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default="[]",
        ),
        sa.Column("auto_accept", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("confidence_threshold", sa.Float(), nullable=False, server_default="0.92"),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column(
            "metadata_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default="{}",
        ),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("updated_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint(
            "mode IN ('deterministic','llm','hybrid')",
            name="ck_entity_resolution_policy_mode",
        ),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"]),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["updated_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "tenant_id",
            "project_id",
            "source_asset_kind",
            "source_asset_id",
            "entity_type_name",
            name="uq_entity_resolution_policy_scope",
            postgresql_nulls_not_distinct=True,
        ),
    )
    op.create_index(
        "ix_entity_resolution_policies_entity_type",
        "entity_resolution_policies",
        ["tenant_id", "entity_type_name", "enabled"],
    )
    op.create_index(
        "ix_entity_resolution_policies_scope",
        "entity_resolution_policies",
        ["tenant_id", "project_id", "source_asset_kind", "source_asset_id"],
    )
    op.create_index(
        op.f("ix_entity_resolution_policies_tenant_id"),
        "entity_resolution_policies",
        ["tenant_id"],
    )

    op.drop_index(
        "ix_entity_resolution_decision_source_kind",
        table_name="entity_resolution_decisions",
    )
    op.alter_column(
        "entity_resolution_decisions",
        "evidence_value",
        type_=sa.String(length=1024),
        existing_type=sa.String(length=2048),
        existing_nullable=False,
    )
    op.alter_column(
        "entity_resolution_decisions",
        "evidence_value",
        new_column_name="matched_value",
        existing_type=sa.String(length=1024),
        existing_nullable=False,
    )
    op.alter_column(
        "entity_resolution_decisions",
        "evidence_label",
        type_=sa.String(length=64),
        existing_type=sa.String(length=128),
        existing_nullable=False,
    )
    op.alter_column(
        "entity_resolution_decisions",
        "evidence_label",
        new_column_name="matched_property",
        existing_type=sa.String(length=64),
        existing_nullable=False,
    )
    op.alter_column(
        "entity_resolution_decisions",
        "source_kind",
        type_=sa.String(length=32),
        existing_type=sa.String(length=64),
        existing_nullable=False,
    )
    op.alter_column(
        "entity_resolution_decisions",
        "source_kind",
        new_column_name="rule_kind",
        existing_type=sa.String(length=32),
        existing_nullable=False,
    )
    op.add_column(
        "entity_resolution_decisions",
        sa.Column("rule_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_foreign_key(
        "entity_resolution_decisions_rule_id_fkey",
        "entity_resolution_decisions",
        "entity_resolution_rules",
        ["rule_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "ix_entity_resolution_decision_rule",
        "entity_resolution_decisions",
        ["rule_id"],
    )
