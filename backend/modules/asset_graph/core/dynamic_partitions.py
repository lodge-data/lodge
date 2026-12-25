"""Dynamic partition spec — partition keys defined at runtime.

Time-based partition specs (HourlyPartitionSpec,
DailyPartitionSpec) enumerate keys by walking a
window — natural for scheduled materializations but wrong for
per-entity assets like ``document.chunks[document_id=...]`` where
the key set is whatever documents exist right now.

Mirrors Dagster's DynamicPartitionsDefinition. Keys are
persisted in the ``dynamic_partition_keys`` table (Alembic 0086)
so they survive worker restart + the per-spec enumeration is a
single index scan rather than walking the entire entity table.

Design choices:

- **Sibling type, not subclass of PartitionSpec.** The time-based
  ABC's ``key_for(dt)`` and ``keys_in(window)`` don't apply to
  dynamic partitions — there's no time dimension. Forcing dynamic
  under that ABC would mean stub methods that raise, which is
  worse than two clean types. Asset decorator widens its
  ``partitions`` slot to accept either.
- **Idempotent add via ON CONFLICT DO NOTHING.** Adding the same
  key twice is a no-op, not an error. New entities arrive in
  bursts (a connector sync registers N documents at once) and
  some flows can naturally call ``add_partition_key`` more than
  once for the same key; treating that as a hard error would
  push the dedup burden onto every caller.
- **String keys, not opaque UUIDs.** Mirrors the time-spec keys
  (``"2026-04-19"``) so ``RunContext.partition_key: Optional[str]``
  stays one type. Callers that want a UUID-keyed partition pass
  ``str(uuid)`` and convert back in their compute fn.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlmodel import Session, col, delete, select

from backend.models.connectors.dynamic_partition_keys import DynamicPartitionKey


@dataclass(frozen=True)
class DynamicPartitionsSpec:
    """A partition dimension whose keys are added/removed at runtime.

    ``name`` is the dimension identifier — e.g. ``"documents"`` for
    a per-document partition. Two assets that share the same
    dimension name share the same partition-key set: a sensor that
    adds a key for ``"documents"`` makes that key visible to every
    asset partitioned on the documents dimension. This mirrors
    Dagster's DynamicPartitionsDefinition where the same name
    aliases to the same backing collection.
    """

    name: str

    def __post_init__(self) -> None:
        # Strip + normalize at construction time. Without this,
        # ``DynamicPartitionsSpec(name="documents ")`` would compare
        # unequal to ``DynamicPartitionsSpec(name="documents")`` and
        # silently get an isolated, empty key set that never
        # intersects with the canonical dimension — the kind of
        # silent mismatch that's painful to diagnose when a config
        # string carries a stray trailing newline or space.
        stripped = self.name.strip()
        if not stripped:
            raise ValueError("DynamicPartitionsSpec.name must be non-empty")
        # Cap at the column width so an over-long name doesn't
        # silently fail at INSERT time. 128 chars is generous for
        # a dimension name; entity ids go in partition_key, not name.
        if len(stripped) > 128:
            raise ValueError("DynamicPartitionsSpec.name max length is 128 chars")
        object.__setattr__(self, "name", stripped)


def add_partition_key(
    session: Session,
    spec: DynamicPartitionsSpec,
    key: str,
) -> None:
    """Register ``key`` under ``spec.name``. Idempotent — re-adding
    is a no-op, not an error. Caller commits.

    Empty strings rejected at the call boundary to keep garbage out
    of the registry. The runtime reads partition keys back as the
    ``RunContext.partition_key`` value, so an empty key would
    silently look like "no partition" and route to the wrong code
    path in the compute function.
    """
    if not key:
        raise ValueError("partition_key must be non-empty")
    if len(key) > 256:
        raise ValueError("partition_key max length is 256 chars")
    stmt = (
        pg_insert(DynamicPartitionKey)
        .values(spec_name=spec.name, partition_key=key)
        .on_conflict_do_nothing(
            index_elements=["spec_name", "partition_key"],
        )
    )
    session.execute(stmt)


def remove_partition_key(
    session: Session,
    spec: DynamicPartitionsSpec,
    key: str,
) -> bool:
    """Unregister ``key`` from ``spec.name``. Returns True if a row
    was removed, False if no such key existed (so callers can
    branch on "actually deleted" vs "wasn't there"). Caller commits.

    Removing a partition does NOT cascade-delete materializations
    or asset_versions tied to that partition — the historical
    record stays. Callers that want to purge that history walk it
    explicitly.
    """
    if not key:
        # Mirror the add_partition_key guard. A caller passing the
        # wrong variable (e.g., an uninitialised string) without
        # this would get False silently — broken contract.
        raise ValueError("partition_key must be non-empty")
    stmt = delete(DynamicPartitionKey).where(
        col(DynamicPartitionKey.spec_name) == spec.name,
        col(DynamicPartitionKey.partition_key) == key,
    )
    result = session.execute(stmt)
    return (result.rowcount or 0) > 0  # type: ignore[attr-defined]


def partition_keys(
    session: Session,
    spec: DynamicPartitionsSpec,
    *,
    limit: Optional[int] = None,
) -> tuple[str, ...]:
    """Every key registered under ``spec.name``, sorted ascending.

    Sorted output makes the result deterministic across calls —
    important for tests pinning iteration order, and for backfill
    UIs that show partition lists.

    ``limit`` caps the row count at the SQL layer when provided.
    Default ``None`` is unlimited and matches the prior behavior
    for in-process callers (sensor handlers, runtime backfill).
    HTTP-facing callers should always pass an explicit ``limit``
    so a fanout dimension with millions of keys can't load the
    entire set into a single response.
    """
    stmt = (
        select(DynamicPartitionKey.partition_key)
        .where(col(DynamicPartitionKey.spec_name) == spec.name)
        .order_by(col(DynamicPartitionKey.partition_key).asc())
    )
    if limit is not None:
        stmt = stmt.limit(limit)
    rows = session.execute(stmt).all()
    return tuple(r[0] for r in rows)


def count_partition_keys(
    session: Session,
    spec: DynamicPartitionsSpec,
) -> int:
    """Count of keys registered under ``spec.name``. Cheap COUNT(*)
    with the index on ``spec_name`` — used by the admin endpoint
    to surface a ``truncated`` flag when ``partition_keys`` was
    capped at the HTTP layer."""
    from sqlalchemy import func

    stmt = (
        select(func.count())
        .select_from(DynamicPartitionKey)
        .where(col(DynamicPartitionKey.spec_name) == spec.name)
    )
    return int(session.execute(stmt).scalar() or 0)


def has_partition_key(
    session: Session,
    spec: DynamicPartitionsSpec,
    key: str,
) -> bool:
    """True iff ``key`` is registered under ``spec.name``. Single
    index lookup; cheap to call repeatedly from a sensor handler
    that wants to skip already-known entities."""
    stmt = (
        select(DynamicPartitionKey.id)
        .where(
            col(DynamicPartitionKey.spec_name) == spec.name,
            col(DynamicPartitionKey.partition_key) == key,
        )
        .limit(1)
    )
    return session.execute(stmt).first() is not None


__all__ = [
    "DynamicPartitionsSpec",
    "add_partition_key",
    "has_partition_key",
    "partition_keys",
    "remove_partition_key",
]
