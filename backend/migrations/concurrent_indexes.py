"""Retry-safe helpers for online index changes in Alembic migrations."""

from __future__ import annotations

import time
from dataclasses import dataclass

import sqlalchemy as sa
from alembic.operations import Operations
from sqlalchemy.exc import OperationalError

from backend.core.db.migration_timeouts import bounded_concurrent_migration_ddl

_ONLINE_LOCK_TIMEOUT_MS = 5_000
#: A build wait worth passing as ``build_lock_timeout_ms`` on production-sized
#: tables. A CREATE INDEX CONCURRENTLY waits on older transactions holding only
#: SHARE UPDATE EXCLUSIVE on the table, which reads and writes do not conflict
#: with, so the wait queues no traffic. Materialization transactions can
#: run for minutes, so with the 5 s default a build would fail every deploy and
#: leave an invalid index behind. Drops keep the short ceiling: their
#: final phase takes ACCESS EXCLUSIVE on the index, and new plans on the table
#: queue behind a waiting request for it.
LONG_BUILD_LOCK_TIMEOUT_MS = 15 * 60 * 1_000
_ONLINE_STATEMENT_TIMEOUT_MS = 30 * 60 * 1_000
# Cold production restores can need more than thirty minutes to read a large heap.
# Only online builds opt in; metadata changes retain their short deadlines.
LONG_BUILD_STATEMENT_TIMEOUT_MS = 90 * 60 * 1_000
_METADATA_STATEMENT_TIMEOUT_MS = 30_000


@dataclass(frozen=True)
class IndexState:
    valid: bool
    definition: str


def _qualified(index_name: str, schema: str | None) -> str:
    return f"{schema}.{index_name}" if schema else index_name


def _index_state(
    operations: Operations, index_name: str, schema: str | None = None
) -> IndexState | None:
    row = (
        operations.get_bind()
        .execute(
            sa.text(
                """
            SELECT pg_index.indisvalid,
                   pg_get_indexdef(pg_index.indexrelid)
              FROM pg_index
              JOIN pg_class ON pg_class.oid = pg_index.indexrelid
             WHERE pg_class.oid = to_regclass(:index_name)
            """
            ),
            {"index_name": _qualified(index_name, schema)},
        )
        .one_or_none()
    )
    if row is None:
        return None
    return IndexState(valid=bool(row.indisvalid), definition=str(row.pg_get_indexdef).lower())


def _matches(
    state: IndexState,
    expected_fragments: tuple[str, ...],
    unexpected_fragments: tuple[str, ...],
) -> bool:
    return (
        state.valid
        and all(fragment.lower() in state.definition for fragment in expected_fragments)
        and not any(fragment.lower() in state.definition for fragment in unexpected_fragments)
    )


def drop_index_concurrently(
    operations: Operations,
    index_name: str,
    *,
    lock_timeout_ms: int = _ONLINE_LOCK_TIMEOUT_MS,
    attempts: int = 1,
    pause_seconds: float = 5.0,
    schema: str | None = None,
) -> None:
    """Drop an index without blocking writes to its table.

    ``attempts`` retries a drop whose lock wait timed out. On a table that
    materialization writes in 50-100 s transactions, one short attempt rarely
    finds a gap; retrying keeps each wait short instead of lengthening it.
    """

    for attempt in range(1, attempts + 1):
        try:
            with operations.get_context().autocommit_block():
                with bounded_concurrent_migration_ddl(
                    operations.get_bind(),
                    lock_timeout_ms=lock_timeout_ms,
                    statement_timeout_ms=_ONLINE_STATEMENT_TIMEOUT_MS,
                ):
                    operations.drop_index(
                        index_name,
                        schema=schema,
                        postgresql_concurrently=True,
                        if_exists=True,
                    )
            return
        except OperationalError as exc:
            lock_not_available = getattr(getattr(exc, "orig", None), "pgcode", None) == "55P03"
            if not lock_not_available or attempt == attempts:
                raise
            time.sleep(pause_seconds)


def ensure_index_concurrently(
    operations: Operations,
    *,
    index_name: str,
    table_name: str,
    columns: list[str | sa.TextClause],
    expected_fragments: tuple[str, ...],
    unexpected_fragments: tuple[str, ...] = (),
    unique: bool = False,
    nulls_not_distinct: bool = False,
    where: sa.TextClause | None = None,
    include: list[str] | None = None,
    using: str | None = None,
    lock_timeout_ms: int = _ONLINE_LOCK_TIMEOUT_MS,
    build_lock_timeout_ms: int | None = None,
    build_statement_timeout_ms: int = _ONLINE_STATEMENT_TIMEOUT_MS,
    schema: str | None = None,
) -> None:
    """Create a valid matching index, repairing interrupted prior attempts.

    PostgreSQL leaves an ``indisvalid = false`` catalog entry when a
    concurrent build is interrupted. ``IF NOT EXISTS`` alone mistakes that
    tombstone for success, so inspect and remove it before retrying.
    """

    if build_statement_timeout_ms <= 0:
        raise ValueError("concurrent index builds require a positive statement timeout")
    state = _index_state(operations, index_name, schema)
    if state is not None and _matches(state, expected_fragments, unexpected_fragments):
        return
    if state is not None:
        drop_index_concurrently(
            operations, index_name, lock_timeout_ms=lock_timeout_ms, schema=schema
        )

    with operations.get_context().autocommit_block():
        with bounded_concurrent_migration_ddl(
            operations.get_bind(),
            lock_timeout_ms=build_lock_timeout_ms or lock_timeout_ms,
            statement_timeout_ms=build_statement_timeout_ms,
        ):
            operations.create_index(
                index_name,
                table_name,
                columns,
                schema=schema,
                unique=unique,
                postgresql_concurrently=True,
                postgresql_nulls_not_distinct=nulls_not_distinct or None,
                postgresql_where=where,
                postgresql_include=include,
                postgresql_using=using,
                if_not_exists=True,
            )

    created = _index_state(operations, index_name, schema)
    if created is None or not _matches(created, expected_fragments, unexpected_fragments):
        raise RuntimeError(f"concurrent index build did not produce a valid {index_name}")


def replace_index_concurrently(
    operations: Operations,
    *,
    index_name: str,
    replacement_name: str,
    table_name: str,
    columns: list[str | sa.TextClause],
    expected_fragments: tuple[str, ...],
    unexpected_fragments: tuple[str, ...] = (),
    unique: bool = False,
    nulls_not_distinct: bool = False,
    where: sa.TextClause | None = None,
    include: list[str] | None = None,
    using: str | None = None,
    lock_timeout_ms: int = _ONLINE_LOCK_TIMEOUT_MS,
    build_lock_timeout_ms: int | None = None,
    build_statement_timeout_ms: int = _ONLINE_STATEMENT_TIMEOUT_MS,
    drop_attempts: int = 1,
) -> None:
    """Build a replacement before dropping the old index, then rename it.

    Building first preserves active uniqueness coverage during a predicate
    change. The rename is metadata-only and remains under the repository's
    migration lock and statement timeouts. ``drop_attempts`` retries the old
    index's drop when its lock wait times out (``drop_index_concurrently``).
    """

    current = _index_state(operations, index_name)
    if current is not None and _matches(current, expected_fragments, unexpected_fragments):
        return

    ensure_index_concurrently(
        operations,
        index_name=replacement_name,
        table_name=table_name,
        columns=columns,
        expected_fragments=expected_fragments,
        unexpected_fragments=unexpected_fragments,
        unique=unique,
        nulls_not_distinct=nulls_not_distinct,
        where=where,
        include=include,
        using=using,
        lock_timeout_ms=lock_timeout_ms,
        build_lock_timeout_ms=build_lock_timeout_ms,
        build_statement_timeout_ms=build_statement_timeout_ms,
    )
    drop_index_concurrently(
        operations, index_name, lock_timeout_ms=lock_timeout_ms, attempts=drop_attempts
    )
    operations.execute(sa.text(f"SET LOCAL lock_timeout = '{_ONLINE_LOCK_TIMEOUT_MS}ms'"))
    operations.execute(
        sa.text(f"SET LOCAL statement_timeout = '{_METADATA_STATEMENT_TIMEOUT_MS}ms'")
    )
    operations.execute(sa.text(f'ALTER INDEX "{replacement_name}" RENAME TO "{index_name}"'))

    replaced = _index_state(operations, index_name)
    if replaced is None or not _matches(replaced, expected_fragments, unexpected_fragments):
        raise RuntimeError(f"index replacement did not produce a valid {index_name}")
