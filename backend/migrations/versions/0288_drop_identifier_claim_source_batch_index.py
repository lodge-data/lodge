"""Drop oversized identifier claim source-batch index.

Revision ID: 0288
Revises: 0287
Create Date: 2026-06-09

The source-batch expression index was added for stress-harness fidelity audits,
but it stores a wide per-claim key including ``metadata_json ->> 'batch_tag'``.
Large projects already carry source asset scope on claims; keeping this
stress-only index on every production claim makes identifier-poor runs look
unhealthy and slows write-heavy ingestion.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "0288"
down_revision = "0287"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.drop_index(
            "ix_entity_identifier_claims_project_source_batch_type_value",
            table_name="entity_identifier_claims",
            postgresql_concurrently=True,
            if_exists=True,
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.create_index(
            "ix_entity_identifier_claims_project_source_batch_type_value",
            "entity_identifier_claims",
            [
                "project_id",
                "source_asset_kind",
                "source_asset_id",
                sa.text("(metadata_json ->> 'batch_tag')"),
                "entity_type_name",
                "namespace_name",
                "normalized_value",
                "entity_id",
                "tenant_id",
            ],
            unique=False,
            postgresql_concurrently=True,
            postgresql_where=sa.text(
                "revoked_at IS NULL "
                "AND entity_id IS NOT NULL "
                "AND normalized_value IS NOT NULL "
                "AND source_asset_kind IS NOT NULL "
                "AND source_asset_id IS NOT NULL "
                "AND metadata_json ? 'batch_tag'"
            ),
            if_not_exists=True,
        )
