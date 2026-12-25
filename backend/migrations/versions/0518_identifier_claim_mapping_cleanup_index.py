"""Index active source-defined claims by mapping cleanup scope.

Revision ID: 0518
Revises: 0517
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

from backend.migrations.concurrent_indexes import drop_index_concurrently, ensure_index_concurrently

revision: str = "0518"
down_revision: Union[str, None] = "0517"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_INDEX = "ix_id_claims_active_tabular_mapping_cleanup"


def upgrade() -> None:
    ensure_index_concurrently(
        op,
        index_name=_INDEX,
        table_name="entity_identifier_claims",
        columns=[
            "project_id",
            "tenant_id",
            "project_branch_id",
            "entity_type_name",
            sa.text("(metadata_json->>'mapping_id')"),
            "id",
        ],
        where=sa.text(
            "revoked_at IS NULL AND metadata_json->>'source' IN "
            "('tabular_mapping.identity_resolution', "
            "'tabular_mapping.identity_resolution.backfill')"
        ),
        expected_fragments=(
            "(project_id, tenant_id, project_branch_id, entity_type_name,",
            "(metadata_json ->> 'mapping_id'::text)",
            ", id)",
            "revoked_at is null",
            "metadata_json ->> 'source'::text",
            "'tabular_mapping.identity_resolution'::text",
            "'tabular_mapping.identity_resolution.backfill'::text",
        ),
    )


def downgrade() -> None:
    drop_index_concurrently(op, _INDEX)
