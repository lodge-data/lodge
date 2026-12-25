"""Add duplicate-block index for identifier claim audits.

Revision ID: 0276
Revises: 0275
Create Date: 2026-06-06

Project-scale resolution audits group source-agnostic identifier claims by
project, tenant, entity type, namespace, normalized value, and entity id. Keep
that shape covered for active claims so duplicate-block audits stay index-only
at GLP-1 and million-entity scale.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "0276"
down_revision = "0275"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.create_index(
            "ix_identifier_claims_project_tenant_type_ns_value_entity",
            "entity_identifier_claims",
            [
                "project_id",
                "tenant_id",
                "entity_type_name",
                "namespace_name",
                "normalized_value",
                "entity_id",
            ],
            postgresql_concurrently=True,
            postgresql_where=sa.text("revoked_at IS NULL AND entity_id IS NOT NULL"),
            if_not_exists=True,
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.drop_index(
            "ix_identifier_claims_project_tenant_type_ns_value_entity",
            table_name="entity_identifier_claims",
            postgresql_concurrently=True,
            if_exists=True,
        )
