"""Persistent registry rows for ``DynamicPartitionsSpec``.

Each row pairs a partition-spec name with a
partition key. Time-based partition specs (HourlyPartitionSpec,
DailyPartitionSpec) are pure compute — they enumerate keys for a
window without storage. Dynamic partitions can't be enumerated
that way: the key set is whatever entities exist, so it must be
persisted somewhere addressable to the runtime.

Mirrors Dagster's DynamicPartitionsDefinition persistence shape.
``tenant_id`` is the standard nullable column kept for forward
compatibility with multi-tenant scoping; today every row lands
NULL.
"""

from __future__ import annotations

from datetime import datetime

from sqlmodel import Field, SQLModel, UniqueConstraint

from backend.models.base import TenantMixin, UUIDMixin, utcnow


class DynamicPartitionKey(UUIDMixin, TenantMixin, SQLModel, table=True):
    """One (spec_name, partition_key) entry.

    Unique on the pair so ``INSERT ON CONFLICT DO NOTHING`` is the
    natural shape of ``add_partition_key`` — re-adding the same
    key is a no-op rather than an error. ``spec_name`` is indexed
    alone so listing one spec's keys is a single index scan.
    """

    __tablename__ = "dynamic_partition_keys"
    __table_args__ = (
        UniqueConstraint(
            "spec_name",
            "partition_key",
            name="uq_dynamic_partition_keys_spec_key",
        ),
    )

    spec_name: str = Field(max_length=128, index=True)
    partition_key: str = Field(max_length=256)
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_column_kwargs={"nullable": False},
    )
