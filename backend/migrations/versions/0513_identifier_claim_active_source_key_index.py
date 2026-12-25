"""Index the active source-defined identifier claim key for rerun merges.

Tabular materialization reruns now look up the active claim for every
staged row instead of inserting a duplicate and revoking the old one. That
probe is (project, entity, namespace, normalized value, source asset) on
unrevoked rows, with tenant and branch matched null-safely. No existing index
carries ``normalized_value`` next to ``entity_id``, so without this one each
of the 50,000 probes per batch fell back to the bare ``entity_id`` index and
filtered the rest.

The equality columns lead. ``tenant_id`` and ``project_branch_id`` trail
because their null-safe match is an OR of two arms, which a btree can check
inside the scan but cannot use to bound the range; leading with them would
leave every probe bounded by ``project_id`` alone.

Revision ID: 0513
Revises: 0512
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

from backend.migrations.concurrent_indexes import (
    drop_index_concurrently,
    ensure_index_concurrently,
)

revision = "0513"
down_revision = "0512"
branch_labels = None
depends_on = None

_INDEX = "ix_id_claims_active_source_key"
_TABLE = "entity_identifier_claims"
_COLUMNS = [
    "project_id",
    "entity_id",
    "namespace_name",
    "normalized_value",
    "source_asset_kind",
    "source_asset_id",
    "tenant_id",
    "project_branch_id",
]


def upgrade() -> None:
    ensure_index_concurrently(
        op,
        index_name=_INDEX,
        table_name=_TABLE,
        columns=_COLUMNS,
        expected_fragments=(
            "(" + ", ".join(_COLUMNS) + ")",
            "where (revoked_at is null)",
        ),
        where=sa.text("revoked_at IS NULL"),
    )


def downgrade() -> None:
    drop_index_concurrently(op, _INDEX)
