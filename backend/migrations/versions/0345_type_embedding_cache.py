"""Persistent type-definition embedding cache.

Type renders were re-embedded for every document (O(types x docs) encoder
calls). Rows key on render hash + encoder model version, so vocabulary edits
and encoder swaps invalidate exactly the affected entries. JSONB vectors:
matching is in-process Python cosine, never SQL ANN.

Revision ID: 0345
Revises: 0344
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "0345"
down_revision = "0344"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "ontology_type_embeddings",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("tenant_id", UUID(as_uuid=True), nullable=True),
        sa.Column(
            "project_id",
            UUID(as_uuid=True),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("type_name", sa.String(length=64), nullable=False),
        sa.Column("render_hash", sa.String(length=64), nullable=False),
        sa.Column("model_version", sa.String(length=128), nullable=False),
        sa.Column("embedding", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.UniqueConstraint(
            "tenant_id",
            "project_id",
            "kind",
            "type_name",
            "model_version",
            name="uq_ontology_type_embeddings_scope",
            postgresql_nulls_not_distinct=True,
        ),
    )
    op.create_index(
        "ix_ontology_type_embeddings_project_id",
        "ontology_type_embeddings",
        ["project_id"],
    )


def downgrade() -> None:
    op.drop_table("ontology_type_embeddings")
