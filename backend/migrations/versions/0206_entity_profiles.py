"""entity profile materializations

Revision ID: 0206
Revises: 0205
Create Date: 2026-05-19 00:00:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0206"
down_revision: Union[str, None] = "0205"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "entity_profiles",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("entity_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("display_name", sa.String(length=512), nullable=False),
        sa.Column("summary", sa.Text(), server_default="", nullable=False),
        sa.Column(
            "profile_properties",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "claim_groups",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column(
            "conflicts",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column(
            "provenance_summary",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "source_counts",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "generated_fields",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "user_overrides",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "user_override_fields",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column("freshness_status", sa.String(length=32), server_default="fresh", nullable=False),
        sa.Column("source_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("materialized_at", sa.DateTime(), nullable=False),
        sa.Column("last_source_at", sa.DateTime(), nullable=True),
        sa.Column("last_user_edit_at", sa.DateTime(), nullable=True),
        sa.Column("projection_run_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.ForeignKeyConstraint(["entity_id"], ["entities.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["projection_run_id"],
            ["ontology_projection_runs.id"],
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "tenant_id",
            "project_id",
            "entity_id",
            name="uq_entity_profiles_entity",
            postgresql_nulls_not_distinct=True,
        ),
    )
    op.create_index(
        "ix_entity_profiles_project",
        "entity_profiles",
        ["tenant_id", "project_id"],
    )
    op.create_index("ix_entity_profiles_entity", "entity_profiles", ["entity_id"])
    op.create_index(
        "ix_entity_profiles_freshness",
        "entity_profiles",
        ["tenant_id", "project_id", "freshness_status"],
    )
    op.create_index(
        "ix_entity_profiles_projection_run",
        "entity_profiles",
        ["projection_run_id"],
    )
    op.create_index(op.f("ix_entity_profiles_tenant_id"), "entity_profiles", ["tenant_id"])


def downgrade() -> None:
    op.drop_index(op.f("ix_entity_profiles_tenant_id"), table_name="entity_profiles")
    op.drop_index("ix_entity_profiles_projection_run", table_name="entity_profiles")
    op.drop_index("ix_entity_profiles_freshness", table_name="entity_profiles")
    op.drop_index("ix_entity_profiles_entity", table_name="entity_profiles")
    op.drop_index("ix_entity_profiles_project", table_name="entity_profiles")
    op.drop_table("entity_profiles")
