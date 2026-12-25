"""Hold document extraction for review.

Adds ``projects.extraction_review_mode`` (``off`` writes extraction straight
into the graph, ``hold`` stores it for review first) and the
``ontology_extraction_reviews`` table that holds one document's extractor
output until a reviewer accepts or rejects it.

The column is added with a constant server default, which Postgres records in
the catalog without rewriting ``projects``.

Revision ID: 0634
Revises: 0633
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0634"
down_revision: Union[str, None] = "0633"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TABLE = "ontology_extraction_reviews"


def upgrade() -> None:
    op.add_column(
        "projects",
        sa.Column(
            "extraction_review_mode",
            sa.String(length=16),
            nullable=False,
            server_default="off",
        ),
    )
    op.create_table(
        _TABLE,
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("project_branch_id", sa.Uuid(), nullable=True),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("projection_run_id", sa.Uuid(), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("extraction", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "allowed_entity_types",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default="[]",
        ),
        sa.Column(
            "allowed_relationship_types",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default="[]",
        ),
        sa.Column("project_relationships", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column("records_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("relations_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "extractor",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default="{}",
        ),
        sa.Column("decided_by", sa.Uuid(), nullable=True),
        sa.Column("decided_at", sa.DateTime(), nullable=True),
        sa.Column("decision_note", sa.Text(), nullable=True),
        sa.Column(
            "excluded",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default="[]",
        ),
        sa.Column("result", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["project_branch_id"], ["project_branches.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["document_id"], ["documents.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["projection_run_id"], ["ontology_projection_runs.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(["decided_by"], ["users.id"], ondelete="SET NULL"),
        sa.CheckConstraint(
            "status IN ('pending','accepted','partially_accepted','rejected','superseded')",
            name="ck_ontology_extraction_reviews_status",
        ),
    )
    op.create_index(f"ix_{_TABLE}_tenant_id", _TABLE, ["tenant_id"])
    op.create_index(f"ix_{_TABLE}_project_branch_id", _TABLE, ["project_branch_id"])
    op.create_index(
        f"ix_{_TABLE}_status", _TABLE, ["tenant_id", "project_id", "status", "created_at"]
    )
    op.create_index(f"ix_{_TABLE}_document", _TABLE, ["document_id", "status"])
    op.create_index(f"ix_{_TABLE}_projection_run", _TABLE, ["projection_run_id"])


def downgrade() -> None:
    op.drop_table(_TABLE)
    op.drop_column("projects", "extraction_review_mode")
