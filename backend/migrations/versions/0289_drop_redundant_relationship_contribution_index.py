"""Drop redundant relationship scale audit indexes.

Revision ID: 0289
Revises: 0288
Create Date: 2026-06-09

The older contribution project/relationship/status index and implicit
relationship-id index are overlapped by the tenant-aware active-bound integrity
index and the broader project/tenant/status/relationship audit index. The
pre-tenant relationship endpoint indexes are likewise superseded by the
project/tenant endpoint index used by the authoritative ontology path. Keeping
all of them at million-edge scale pushes relationship storage over the health
gate without adding a distinct hot path.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "0289"
down_revision = "0288"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.drop_index(
            "ix_ontology_relationship_contrib_project_rel_status",
            table_name="ontology_relationship_contributions",
            postgresql_concurrently=True,
            if_exists=True,
        )
        op.drop_index(
            "ix_ontology_relationship_contributions_relationship_id",
            table_name="ontology_relationship_contributions",
            postgresql_concurrently=True,
            if_exists=True,
        )
        op.drop_index(
            "ix_entity_relationships_project_from_to_type",
            table_name="entity_relationships",
            postgresql_concurrently=True,
            if_exists=True,
        )
        op.drop_index(
            "ix_entity_relationships_from_to_type",
            table_name="entity_relationships",
            postgresql_concurrently=True,
            if_exists=True,
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.create_index(
            "ix_ontology_relationship_contributions_relationship_id",
            "ontology_relationship_contributions",
            ["relationship_id"],
            postgresql_concurrently=True,
            if_not_exists=True,
        )
        op.create_index(
            "ix_ontology_relationship_contrib_project_rel_status",
            "ontology_relationship_contributions",
            ["project_id", "relationship_id", "status"],
            unique=False,
            postgresql_concurrently=True,
            postgresql_where=sa.text("relationship_id IS NOT NULL"),
            if_not_exists=True,
        )
        op.create_index(
            "ix_entity_relationships_from_to_type",
            "entity_relationships",
            ["from_entity_id", "to_entity_id", "relationship_type"],
            postgresql_concurrently=True,
            if_not_exists=True,
        )
        op.create_index(
            "ix_entity_relationships_project_from_to_type",
            "entity_relationships",
            ["project_id", "from_entity_id", "to_entity_id", "relationship_type"],
            postgresql_concurrently=True,
            if_not_exists=True,
        )
