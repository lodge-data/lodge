"""Index ontology text values without truncating long evidence.

Revision ID: 0364
Revises: 0363
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0364"
down_revision = "0363"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_index("ix_ontology_prop_values_text", table_name="ontology_property_values")
    op.create_index(
        "ix_ontology_prop_values_text",
        "ontology_property_values",
        ["project_id", "tenant_id", "property_name", sa.text("md5(value_text)")],
        postgresql_include=["entity_id", "relationship_id"],
        postgresql_where=sa.text("value_text IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_ontology_prop_values_text", table_name="ontology_property_values")
    op.create_index(
        "ix_ontology_prop_values_text",
        "ontology_property_values",
        ["project_id", "tenant_id", "property_name", "value_text"],
        postgresql_include=["entity_id", "relationship_id"],
        postgresql_where=sa.text("value_text IS NOT NULL"),
    )
