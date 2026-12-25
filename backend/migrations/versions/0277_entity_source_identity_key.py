"""Add source identity key to entity read model.

Revision ID: 0277
Revises: 0276
Create Date: 2026-06-06 17:45:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0277"
down_revision = "0276"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("entities", sa.Column("source_identity_key", sa.String(length=128)))
    op.add_column("entities", sa.Column("source_mapping_id", sa.UUID()))
    op.execute(
        """
        UPDATE entities e
        SET
            source_identity_key = coalesce(
                e.source_identity_key,
                NULLIF(e.properties::jsonb #>> '{_tabular,row_key}', '')
            ),
            source_mapping_id = coalesce(
                e.source_mapping_id,
                NULLIF(e.properties::jsonb #>> '{_tabular,mapping_id}', '')::uuid
            )
        WHERE (source_identity_key IS NULL OR source_mapping_id IS NULL)
          AND source_asset_kind = 'datatable'
          AND properties::jsonb #> '{_tabular,row_key}' IS NOT NULL
          AND properties::jsonb #> '{_tabular,mapping_id}' IS NOT NULL
        """
    )
    with op.get_context().autocommit_block():
        op.create_index(
            "ix_entities_project_tenant_source_identity",
            "entities",
            [
                "project_id",
                "tenant_id",
                "entity_type",
                "source_asset_id",
                "source_mapping_id",
                "archived_at",
                "source_identity_key",
            ],
            postgresql_concurrently=True,
            postgresql_where=sa.text("source_identity_key IS NOT NULL"),
            if_not_exists=True,
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.drop_index(
            "ix_entities_project_tenant_source_identity",
            table_name="entities",
            postgresql_concurrently=True,
            if_exists=True,
        )
    op.drop_column("entities", "source_mapping_id")
    op.drop_column("entities", "source_identity_key")
