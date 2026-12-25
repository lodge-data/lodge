"""add ontology tables (entities, relationships, schemas)

Revision ID: 0008
Revises: 0007
Create Date: 2026-04-03 00:00:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0008"
down_revision: Union[str, None] = "0007"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Enable pg_trgm for fuzzy entity matching
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")

    op.create_table(
        "entities",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "project_id", sa.Uuid(), sa.ForeignKey("projects.id"), nullable=False, index=True
        ),
        sa.Column("entity_type", sa.String(64), nullable=False, index=True),
        sa.Column("canonical_name", sa.String(512), nullable=False),
        sa.Column("aliases", sa.ARRAY(sa.String), nullable=False, server_default="{}"),
        sa.Column("properties", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("mention_count", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("source_documents", sa.ARRAY(sa.String), nullable=False, server_default="{}"),
        sa.Column("context_summary", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )

    # Trigram index for fast fuzzy name matching
    op.execute(
        "CREATE INDEX idx_entities_name_trgm ON entities USING gin (canonical_name gin_trgm_ops)"
    )

    op.create_table(
        "entity_relationships",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "project_id", sa.Uuid(), sa.ForeignKey("projects.id"), nullable=False, index=True
        ),
        sa.Column(
            "from_entity_id", sa.Uuid(), sa.ForeignKey("entities.id"), nullable=False, index=True
        ),
        sa.Column(
            "to_entity_id", sa.Uuid(), sa.ForeignKey("entities.id"), nullable=False, index=True
        ),
        sa.Column("relationship_type", sa.String(64), nullable=False),
        sa.Column("properties", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("source_chunk_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )

    op.create_table(
        "ontology_schemas",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "project_id", sa.Uuid(), sa.ForeignKey("projects.id"), nullable=False, unique=True
        ),
        sa.Column("entity_types", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("relationship_types", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("ontology_schemas")
    op.drop_table("entity_relationships")
    op.execute("DROP INDEX IF EXISTS idx_entities_name_trgm")
    op.drop_table("entities")
