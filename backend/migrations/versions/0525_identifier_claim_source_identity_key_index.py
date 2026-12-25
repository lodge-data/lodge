"""Bound source-defined claim rerun probes by the complete source key.

Revision ID: 0525
Revises: 0524
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

from backend.migrations.concurrent_indexes import (
    replace_index_concurrently,
)

revision = "0525"
down_revision = "0524"
branch_labels = None
depends_on = None

_INDEX = "ix_id_claims_active_source_key"
_REPLACEMENT = "ix_id_claims_active_source_key_v2"
_TABLE = "entity_identifier_claims"
_UPGRADED_COLUMNS = [
    "project_id",
    "entity_id",
    "namespace_name",
    "normalized_value",
    "source_asset_kind",
    "source_asset_id",
    sa.text("(metadata_json->>'mapping_id')"),
    sa.text("(metadata_json->>'source_column')"),
    sa.text("(source_locator->>'row_key')"),
    "tenant_id",
    "project_branch_id",
]
_ORIGINAL_COLUMNS = _UPGRADED_COLUMNS[:6] + _UPGRADED_COLUMNS[9:]


def upgrade() -> None:
    # 0513's prefix only bounded the entity/value portion of a source claim.
    # Replace it in place so existing plans and contract checks keep the same
    # index name while metadata/locator expressions become index conditions.
    replace_index_concurrently(
        op,
        index_name=_INDEX,
        replacement_name=_REPLACEMENT,
        table_name=_TABLE,
        columns=_UPGRADED_COLUMNS,
        expected_fragments=(
            "project_id, entity_id, namespace_name, normalized_value",
            "metadata_json",
            "source_locator",
            "where ((revoked_at is null)",
        ),
        where=sa.text(
            "revoked_at IS NULL AND metadata_json->>'source' IN ("
            "'tabular_mapping.identity_resolution', "
            "'tabular_mapping.identity_resolution.backfill')"
        ),
    )


def downgrade() -> None:
    # Rebuild the 0513 key rather than leaving the upgraded name with a
    # predicate that older code does not expect.
    replace_index_concurrently(
        op,
        index_name=_INDEX,
        replacement_name=_REPLACEMENT,
        table_name=_TABLE,
        columns=_ORIGINAL_COLUMNS,
        expected_fragments=(
            "(project_id, entity_id, namespace_name, normalized_value, "
            "source_asset_kind, source_asset_id, tenant_id, project_branch_id)",
            "where (revoked_at is null)",
        ),
        where=sa.text("revoked_at IS NULL"),
    )
