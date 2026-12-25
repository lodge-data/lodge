"""create dynamic_partition_keys table

Revision ID: 0086
Revises: 0085
Create Date: 2026-04-25 17:00:00.000000

DB-backed registry for ``DynamicPartitionsSpec``. Each row is one
(spec_name, key) pair: e.g. spec_name='documents',
key='<document-uuid>'. Mirrors
the persistence model Dagster's DynamicPartitionsDefinition uses
so partition keys survive process restart + rebalances.

Unique on (spec_name, key) so add_partition_key is naturally
idempotent via INSERT ON CONFLICT DO NOTHING. ``spec_name``
indexed on its own so listing one spec's keys is a single index
scan.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0086"
down_revision: Union[str, None] = "0085"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def upgrade() -> None:
    if _has_table("dynamic_partition_keys"):
        return
    op.create_table(
        "dynamic_partition_keys",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("spec_name", sa.String(length=128), nullable=False),
        sa.Column("partition_key", sa.String(length=256), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.UniqueConstraint(
            "spec_name",
            "partition_key",
            name="uq_dynamic_partition_keys_spec_key",
        ),
    )
    op.create_index(
        "ix_dynamic_partition_keys_spec",
        "dynamic_partition_keys",
        ["spec_name"],
    )


def downgrade() -> None:
    if not _has_table("dynamic_partition_keys"):
        return
    op.drop_index(
        "ix_dynamic_partition_keys_spec",
        table_name="dynamic_partition_keys",
    )
    op.drop_table("dynamic_partition_keys")
