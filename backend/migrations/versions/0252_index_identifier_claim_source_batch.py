"""Index source-batch identifier claim audits.

Revision ID: 0252
Revises: 0251
Create Date: 2026-06-02 09:35:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0252"
down_revision: Union[str, None] = "0251"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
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
        postgresql_where=sa.text(
            "revoked_at IS NULL "
            "AND entity_id IS NOT NULL "
            "AND normalized_value IS NOT NULL "
            "AND source_asset_kind IS NOT NULL "
            "AND source_asset_id IS NOT NULL "
            "AND metadata_json ? 'batch_tag'"
        ),
    )


def downgrade() -> None:
    op.drop_index(
        "ix_entity_identifier_claims_project_source_batch_type_value",
        table_name="entity_identifier_claims",
    )
