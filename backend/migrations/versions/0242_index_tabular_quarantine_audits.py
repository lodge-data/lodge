"""Index ontology scale audit and resolution lookups.

Revision ID: 0236
Revises: 0235
Create Date: 2026-06-01 17:25:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0242"
down_revision: Union[str, None] = "0241"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_index(
        "ix_entity_tabular_contrib_project_entity_mapping",
        "entity_tabular_contributions",
        ["project_id", "entity_id", "mapping_id"],
        unique=False,
        postgresql_where=sa.text("entity_id IS NOT NULL"),
    )
    op.create_index(
        "ix_entity_tabular_contrib_project_relationship_mapping",
        "entity_tabular_contributions",
        ["project_id", "relationship_id", "mapping_id"],
        unique=False,
        postgresql_where=sa.text("relationship_id IS NOT NULL"),
    )
    op.create_index(
        "ix_ontology_entity_contrib_project_canonical_status",
        "ontology_entity_contributions",
        ["project_id", "canonical_entity_id", "status"],
        unique=False,
        postgresql_where=sa.text("canonical_entity_id IS NOT NULL"),
    )
    op.create_index(
        "ix_ontology_relationship_contrib_project_rel_status",
        "ontology_relationship_contributions",
        ["project_id", "relationship_id", "status"],
        unique=False,
        postgresql_where=sa.text("relationship_id IS NOT NULL"),
    )
    op.create_index(
        "ix_ontology_relationship_contrib_project_status_projector",
        "ontology_relationship_contributions",
        ["project_id", "status", "projector_id"],
        unique=False,
        postgresql_ops={"projector_id": "text_pattern_ops"},
        postgresql_where=sa.text("projector_id IS NOT NULL"),
    )
    op.create_index(
        "ix_entity_identifier_claims_project_type_namespace_value",
        "entity_identifier_claims",
        ["project_id", "entity_type_name", "namespace_name", "normalized_value", "entity_id"],
        unique=False,
        postgresql_where=sa.text("revoked_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_index(
        "ix_entity_identifier_claims_project_type_namespace_value",
        table_name="entity_identifier_claims",
    )
    op.drop_index(
        "ix_ontology_relationship_contrib_project_status_projector",
        table_name="ontology_relationship_contributions",
    )
    op.drop_index(
        "ix_ontology_relationship_contrib_project_rel_status",
        table_name="ontology_relationship_contributions",
    )
    op.drop_index(
        "ix_ontology_entity_contrib_project_canonical_status",
        table_name="ontology_entity_contributions",
    )
    op.drop_index(
        "ix_entity_tabular_contrib_project_relationship_mapping",
        table_name="entity_tabular_contributions",
    )
    op.drop_index(
        "ix_entity_tabular_contrib_project_entity_mapping",
        table_name="entity_tabular_contributions",
    )
