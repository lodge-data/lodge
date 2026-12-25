"""share geocode provider cache

Revision ID: 0492
Revises: 0491
Create Date: 2026-08-28 00:00:00.000000

Deduplicates existing geocode results across tenants, retaining the freshest
row for each provider contract and normalized query, then moves those rows to
deployment scope. Other provider-cache operations remain tenant-scoped.
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0492"
down_revision: Union[str, None] = "0491"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        WITH ranked AS (
            SELECT id,
                   row_number() OVER (
                       PARTITION BY provider, operation_kind, query_hash, config_hash
                       ORDER BY updated_at DESC, expires_at DESC, id DESC
                   ) AS rank
            FROM managed_provider_cache
            WHERE operation_kind = 'geocode'
        )
        DELETE FROM managed_provider_cache
        WHERE id IN (SELECT id FROM ranked WHERE rank > 1)
        """
    )
    op.execute(
        """
        UPDATE managed_provider_cache
        SET tenant_id = NULL
        WHERE operation_kind = 'geocode' AND tenant_id IS NOT NULL
        """
    )


def downgrade() -> None:
    # Deployment-scoped cache rows cannot be assigned back to their original
    # tenants. Cache data is derived, so retaining the rows is safer than
    # deleting them; a tenant-scoped runtime will simply repopulate its cache.
    pass
