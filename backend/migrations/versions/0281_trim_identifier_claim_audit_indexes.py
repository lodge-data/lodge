"""Trim project-scale identifier claim audit indexes.

Revision ID: 0281
Revises: 0280
Create Date: 2026-06-07

The original identifier-claim audit covering index included the full
``source_locator`` JSONB payload for every claim. On the GLP-1 stress dataset
that single index grew past 600 MiB. Keep the hot audit paths index-backed with
small active-claim and missing-locator partial indexes instead.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "0281"
down_revision = "0280"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.create_index(
            "ix_id_claims_active_type_ns_entity_located",
            "entity_identifier_claims",
            [
                "project_id",
                "tenant_id",
                "entity_type_name",
                "namespace_name",
                "entity_id",
                sa.text(
                    "(source_locator IS NOT NULL "
                    "AND source_locator != '{}'::jsonb "
                    "AND source_locator != 'null'::jsonb)"
                ),
            ],
            postgresql_concurrently=True,
            postgresql_where=sa.text("revoked_at IS NULL AND entity_id IS NOT NULL"),
            if_not_exists=True,
        )
        op.create_index(
            "ix_id_claims_missing_locator_entity",
            "entity_identifier_claims",
            [
                "project_id",
                "tenant_id",
                "entity_id",
                "source_asset_kind",
                "source_asset_id",
                "entity_type_name",
                "namespace_name",
            ],
            postgresql_concurrently=True,
            postgresql_where=sa.text(
                "revoked_at IS NULL "
                "AND (source_locator IS NULL "
                "OR source_locator = '{}'::jsonb "
                "OR source_locator = 'null'::jsonb)"
            ),
            if_not_exists=True,
        )
        op.drop_index(
            "ix_identifier_claims_project_tenant_type_ns_cover",
            table_name="entity_identifier_claims",
            postgresql_concurrently=True,
            if_exists=True,
        )
        op.drop_index(
            "ix_entity_identifier_claims_project_type_namespace_value",
            table_name="entity_identifier_claims",
            postgresql_concurrently=True,
            if_exists=True,
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.create_index(
            "ix_entity_identifier_claims_project_type_namespace_value",
            "entity_identifier_claims",
            ["project_id", "entity_type_name", "namespace_name", "normalized_value", "entity_id"],
            postgresql_concurrently=True,
            postgresql_where=sa.text("revoked_at IS NULL"),
            if_not_exists=True,
        )
        op.create_index(
            "ix_identifier_claims_project_tenant_type_ns_cover",
            "entity_identifier_claims",
            [
                "project_id",
                "tenant_id",
                "revoked_at",
                "entity_type_name",
                "namespace_name",
                "entity_id",
            ],
            postgresql_concurrently=True,
            postgresql_include=["source_locator"],
            if_not_exists=True,
        )
        op.drop_index(
            "ix_id_claims_missing_locator_entity",
            table_name="entity_identifier_claims",
            postgresql_concurrently=True,
            if_exists=True,
        )
        op.drop_index(
            "ix_id_claims_active_type_ns_entity_located",
            table_name="entity_identifier_claims",
            postgresql_concurrently=True,
            if_exists=True,
        )
