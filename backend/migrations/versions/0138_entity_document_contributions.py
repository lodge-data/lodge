"""add entity document contributions

Revision ID: 0138
Revises: 0137
Create Date: 2026-04-30
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0138"
down_revision = "0137"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "entity_document_contributions",
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("document_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("entity_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("relationship_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("mention_count", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["document_id"], ["documents.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["entity_id"], ["entities.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["relationship_id"],
            ["entity_relationships.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "tenant_id",
            "document_id",
            "entity_id",
            name="uq_entity_doc_contrib_entity",
        ),
        sa.UniqueConstraint(
            "tenant_id",
            "document_id",
            "relationship_id",
            name="uq_entity_doc_contrib_relationship",
        ),
    )
    op.create_index(
        "ix_entity_doc_contrib_document",
        "entity_document_contributions",
        ["tenant_id", "document_id"],
    )
    op.create_index(
        "ix_entity_doc_contrib_entity",
        "entity_document_contributions",
        ["tenant_id", "entity_id"],
    )
    op.create_index(
        op.f("ix_entity_document_contributions_document_id"),
        "entity_document_contributions",
        ["document_id"],
    )
    op.create_index(
        op.f("ix_entity_document_contributions_entity_id"),
        "entity_document_contributions",
        ["entity_id"],
    )
    op.create_index(
        op.f("ix_entity_document_contributions_project_id"),
        "entity_document_contributions",
        ["project_id"],
    )
    op.create_index(
        op.f("ix_entity_document_contributions_relationship_id"),
        "entity_document_contributions",
        ["relationship_id"],
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_entity_document_contributions_relationship_id"),
        table_name="entity_document_contributions",
    )
    op.drop_index(
        op.f("ix_entity_document_contributions_project_id"),
        table_name="entity_document_contributions",
    )
    op.drop_index(
        op.f("ix_entity_document_contributions_entity_id"),
        table_name="entity_document_contributions",
    )
    op.drop_index(
        op.f("ix_entity_document_contributions_document_id"),
        table_name="entity_document_contributions",
    )
    op.drop_index("ix_entity_doc_contrib_entity", table_name="entity_document_contributions")
    op.drop_index("ix_entity_doc_contrib_document", table_name="entity_document_contributions")
    op.drop_table("entity_document_contributions")
