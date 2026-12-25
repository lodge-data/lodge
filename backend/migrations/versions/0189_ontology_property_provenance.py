"""add ontology property provenance

Revision ID: 0189
Revises: 0188
Create Date: 2026-05-13 17:00:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0189"
down_revision: Union[str, None] = "0188"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "ontology_property_provenance",
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("target_kind", sa.String(length=32), nullable=False),
        sa.Column("entity_id", sa.Uuid(), nullable=True),
        sa.Column("relationship_id", sa.Uuid(), nullable=True),
        sa.Column("property_name", sa.String(length=256), nullable=False),
        sa.Column("value_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("value_type", sa.String(length=32), nullable=False),
        sa.Column("source_kind", sa.String(length=64), nullable=False),
        sa.Column("source_id", sa.Uuid(), nullable=False),
        sa.Column("source_locator", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("output_locator", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("mapping_id", sa.Uuid(), nullable=True),
        sa.Column("materialization_run_id", sa.Uuid(), nullable=True),
        sa.Column("entity_tabular_contribution_id", sa.Uuid(), nullable=True),
        sa.Column("entity_document_contribution_id", sa.Uuid(), nullable=True),
        sa.Column("source_transaction_id", sa.Uuid(), nullable=True),
        sa.Column("document_id", sa.Uuid(), nullable=True),
        sa.Column("document_chunk_id", sa.Uuid(), nullable=True),
        sa.Column(
            "source_columns",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column(
            "identity_values",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("emitter", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.ForeignKeyConstraint(["document_chunk_id"], ["document_chunks.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["document_id"], ["documents.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["entity_id"], ["entities.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["entity_document_contribution_id"],
            ["entity_document_contributions.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["entity_tabular_contribution_id"],
            ["entity_tabular_contributions.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["materialization_run_id"],
            ["tabular_ontology_materialization_runs.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["mapping_id"], ["tabular_ontology_mappings.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["relationship_id"],
            ["entity_relationships.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["source_transaction_id"],
            ["data_table_transactions.id"],
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_ontology_property_prov_entity_property",
        "ontology_property_provenance",
        ["tenant_id", "entity_id", "property_name"],
    )
    op.create_index(
        "ix_ontology_property_prov_relationship_property",
        "ontology_property_provenance",
        ["tenant_id", "relationship_id", "property_name"],
    )
    op.create_index(
        "ix_ontology_property_prov_source",
        "ontology_property_provenance",
        ["tenant_id", "source_kind", "source_id"],
    )
    op.create_index(
        "ix_ontology_property_prov_mapping",
        "ontology_property_provenance",
        ["mapping_id", "materialization_run_id"],
    )
    op.create_index(
        "ix_ontology_property_prov_document",
        "ontology_property_provenance",
        ["document_id"],
    )
    op.create_index(
        "ix_ontology_property_prov_value",
        "ontology_property_provenance",
        ["value_fingerprint"],
    )


def downgrade() -> None:
    op.drop_index("ix_ontology_property_prov_value", table_name="ontology_property_provenance")
    op.drop_index("ix_ontology_property_prov_document", table_name="ontology_property_provenance")
    op.drop_index("ix_ontology_property_prov_mapping", table_name="ontology_property_provenance")
    op.drop_index("ix_ontology_property_prov_source", table_name="ontology_property_provenance")
    op.drop_index(
        "ix_ontology_property_prov_relationship_property",
        table_name="ontology_property_provenance",
    )
    op.drop_index(
        "ix_ontology_property_prov_entity_property",
        table_name="ontology_property_provenance",
    )
    op.drop_table("ontology_property_provenance")
