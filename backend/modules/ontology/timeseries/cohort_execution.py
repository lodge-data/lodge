"""Plan and execute bounded normalized cohort aggregation jobs."""

from __future__ import annotations

import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from contextvars import copy_context
from threading import BoundedSemaphore, Lock
from typing import Any, Sequence
from weakref import WeakKeyDictionary

from sqlalchemy import text
from sqlmodel import Session

from backend.config import settings
from backend.core.clients.pool_headroom import pool_connection_capacity
from backend.modules.ontology.timeseries.cache_freshness import cache_freshness_sql
from backend.modules.ontology.timeseries.cohort_chunks import owner_preserving_chunks
from backend.modules.ontology.timeseries.cohort_queries import (
    UNIQUE_SOURCE_COHORT_SUMMARY_QUERY,
    query_cohort_rows,
)
from backend.modules.ontology.timeseries.source_matrix_query import (
    SOURCE_MATRIX_COHORT_SUMMARY_QUERY,
    SOURCE_MATRIX_FIRST_LAST_COHORT_SUMMARY_QUERY,
    SOURCE_MATRIX_LAST_COHORT_SUMMARY_QUERY,
)

_MAX_CHILD_SESSION_SLOTS = 6
_COHORT_DB_SLOTS_LOCK = Lock()
_COHORT_DB_SLOTS: WeakKeyDictionary[Any, tuple[int, BoundedSemaphore]] = WeakKeyDictionary()


def _child_session_slot_count(session: Session) -> int:
    """Keep child queries inside the actual engine's connection capacity."""

    capacity = pool_connection_capacity(session.get_bind().engine)
    return max(
        0,
        min(_MAX_CHILD_SESSION_SLOTS, capacity - settings.worker_threads),
    )


def _child_session_slots(session: Session, count: int) -> BoundedSemaphore:
    pool = session.get_bind().engine.pool
    with _COHORT_DB_SLOTS_LOCK:
        existing = _COHORT_DB_SLOTS.get(pool)
        if existing is None or existing[0] != count:
            existing = (count, BoundedSemaphore(count))
            _COHORT_DB_SLOTS[pool] = existing
        return existing[1]


@contextmanager
def _cohort_db_slot(slots: BoundedSemaphore):
    slots.acquire()
    try:
        yield
    finally:
        slots.release()


def build_cohort_jobs(
    session: Session,
    *,
    sources: Sequence[Any],
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    property_names: Sequence[str],
    overlap_query: Any,
    chunk_size: int,
    allow_matrix: bool = True,
) -> list[tuple[Any, list[Any]]]:
    """Prefer fresh matrices for unique owners and preserve overlap semantics."""

    owner_counts = Counter(source.owner_id for source in sources)
    unique = [source for source in sources if owner_counts[source.owner_id] == 1]
    overlap = [source for source in sources if owner_counts[source.owner_id] > 1]
    matrix_ids = (
        _matrix_ready_source_ids(
            session,
            sources=unique,
            project_id=project_id,
            tenant_id=tenant_id,
            property_names=property_names,
        )
        if allow_matrix
        else set()
    )
    matrix = [source for source in unique if source.source_ref_id in matrix_ids]
    fallback = [source for source in unique if source.source_ref_id not in matrix_ids]
    jobs = _chunked_jobs(SOURCE_MATRIX_COHORT_SUMMARY_QUERY, matrix, chunk_size)
    jobs.extend(_chunked_jobs(UNIQUE_SOURCE_COHORT_SUMMARY_QUERY, fallback, chunk_size))
    jobs.extend((overlap_query, chunk) for chunk in owner_preserving_chunks(overlap, chunk_size))
    return jobs


def execute_cohort_jobs(
    session: Session,
    *,
    jobs: Sequence[tuple[Any, list[Any]]],
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    property_names: Sequence[str],
    request: Any,
    max_workers: int,
    denied_source_fields: Sequence[str] | None = None,
) -> list[dict[str, Any]]:
    """Run aggregate jobs without sharing a Session across workers."""

    denied_by_source: dict[str, list[str]] = {}
    for pair in denied_source_fields or ():
        source_id, _, _ = pair.partition("/")
        denied_by_source.setdefault(source_id, []).append(pair)

    def read(worker_session: Session, job: tuple[Any, list[Any]]) -> list[dict[str, Any]]:
        query, chunk = job
        chunk_denials = [
            pair for source in chunk for pair in denied_by_source.get(str(source.source_ref_id), ())
        ]
        if (
            query is SOURCE_MATRIX_COHORT_SUMMARY_QUERY
            and not request.include_source_refs
            and request.value_fields is not None
        ):
            fields = set(request.value_fields)
            if request.projection is None and fields == {"last"}:
                query = SOURCE_MATRIX_LAST_COHORT_SUMMARY_QUERY
            elif request.projection is not None and fields == {"first", "last"}:
                query = SOURCE_MATRIX_FIRST_LAST_COHORT_SUMMARY_QUERY
        return query_cohort_rows(
            worker_session,
            query=query,
            sources=chunk,
            project_id=project_id,
            tenant_id=tenant_id,
            property_names=property_names,
            request=request,
            denied_source_fields=chunk_denials or None,
        )

    if len(jobs) == 1:
        return read(session, jobs[0])
    if not jobs:
        return []
    child_session_slots = _child_session_slot_count(session)
    if child_session_slots == 0 or max_workers <= 1:
        return [row for job in jobs for row in read(session, job)]
    rows: list[dict[str, Any]] = []
    bind = session.get_bind()
    slots = _child_session_slots(session, child_session_slots)

    def read_parallel(job: tuple[Any, list[Any]]) -> list[dict[str, Any]]:
        with _cohort_db_slot(slots), Session(bind) as worker_session:
            return read(worker_session, job)

    with ThreadPoolExecutor(
        max_workers=min(max_workers - 1, len(jobs) - 1, child_session_slots),
        thread_name_prefix="ontology-cohort",
    ) as executor:
        # Each job needs its own context: a Context cannot run concurrently,
        # and new threads otherwise lose the caller's tenant, principal, and
        # branch before their database session is stamped.
        futures = [executor.submit(copy_context().run, read_parallel, job) for job in jobs[1:]]
        # The caller already holds this connection. Use it on its own thread
        # while child sessions use only the pool's reserved headroom.
        rows.extend(read(session, jobs[0]))
        for future in futures:
            rows.extend(future.result())
    return rows


def _chunked_jobs(query: Any, sources: Sequence[Any], size: int) -> list[tuple[Any, list[Any]]]:
    return [(query, list(sources[index : index + size])) for index in range(0, len(sources), size)]


def _matrix_ready_source_ids(
    session: Session,
    *,
    sources: Sequence[Any],
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    property_names: Sequence[str],
) -> set[uuid.UUID]:
    if not sources:
        return set()
    rows = session.execute(
        text(
            f"""
            SELECT DISTINCT matrix.source_ref_id
            FROM entity_timeseries_source_cache matrix
            JOIN entity_timeseries_source_refs source ON source.id = matrix.source_ref_id
            JOIN data_tables datatable ON datatable.id = source.datatable_id
            WHERE matrix.source_ref_id = ANY(CAST(:source_ref_ids AS uuid[]))
              AND source.project_id = :project_id
              AND source.tenant_id IS NOT DISTINCT FROM CAST(:tenant_id AS uuid)
              AND matrix.tenant_id IS NOT DISTINCT FROM source.tenant_id
              AND matrix.entity_id = source.entity_id
              AND matrix.mapping_id = source.mapping_id
              AND datatable.archived_at IS NULL
              AND datatable.live_transaction_id IS NOT NULL
              AND matrix.source_transaction_id = datatable.live_transaction_id
              AND {cache_freshness_sql("matrix", "source")}
              AND matrix.property_names @> CAST(:property_names AS text[])
            """
        ),
        {
            "source_ref_ids": [source.source_ref_id for source in sources],
            "project_id": project_id,
            "tenant_id": tenant_id,
            "property_names": list(dict.fromkeys(property_names)),
        },
    ).scalars()
    return {uuid.UUID(str(source_id)) for source_id in rows}


__all__ = ["build_cohort_jobs", "execute_cohort_jobs"]
