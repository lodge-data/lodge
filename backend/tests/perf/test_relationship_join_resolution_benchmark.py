"""Opt-in old-vs-streamed benchmark for spill-backed join targets."""

from __future__ import annotations

import json
import os
import threading
import tracemalloc
import uuid
from dataclasses import dataclass
from multiprocessing import get_context
from multiprocessing.connection import Connection
from time import perf_counter, process_time

import pytest

from backend.modules.ontology.tabular_mapping.materialization import join_targets
from backend.modules.ontology.tabular_mapping.materialization.join_targets import JoinTargetStore
from backend.modules.ontology.tabular_mapping.materialization.keys import _row_key
from backend.tests.perf.relationship_benchmark_memory import PeakRssSampler

pytestmark = pytest.mark.skipif(
    os.environ.get("LODGE_RUN_RELATIONSHIP_RESOLUTION_BENCHMARK") != "1",
    reason="set LODGE_RUN_RELATIONSHIP_RESOLUTION_BENCHMARK=1",
)

_SOURCE_ROWS = int(os.environ.get("LODGE_JOIN_BENCHMARK_SOURCE_ROWS", "10000"))
_FANOUT = int(os.environ.get("LODGE_JOIN_BENCHMARK_FANOUT", "8"))
_MEMORY_LIMIT = os.environ.get("LODGE_JOIN_BENCHMARK_MEMORY_LIMIT", "64MB")
_TRACE_MEMORY = os.environ.get("LODGE_JOIN_BENCHMARK_TRACEMALLOC") == "1"


@dataclass(frozen=True)
class _JoinMeasurement:
    wall_seconds: float
    cpu_seconds: float
    peak_bytes: int
    peak_rss_bytes: int
    retained_identities: int
    max_buffered_matches: int
    scratch_bytes: int
    peak_spill_bytes: int
    cursor_queries: int
    build_seconds: float
    cursor_seconds: float
    resolved: int
    checksum: int
    scratch_removed: bool


def _relationship() -> dict[str, object]:
    return {
        "relationship_type": "high_fanout",
        "source_columns": ["source_id"],
        "target_identity_columns": ["target_id"],
        "join_table_id": str(uuid.uuid4()),
        "join_source_columns": ["source_id"],
        "join_target_columns": ["target_id"],
    }


def _populate(store: JoinTargetStore) -> None:
    for start in range(0, _SOURCE_ROWS, 1000):
        source_rows = range(start, min(start + 1000, _SOURCE_ROWS))
        store.add_join_column_rows(
            [0],
            ["source_id", "target_id"],
            [
                (source_id, f"target-{source_id}-{fanout}")
                for source_id in source_rows
                for fanout in range(_FANOUT)
            ],
        )
        for source_id in range(start, min(start + 1000, _SOURCE_ROWS)):
            store.add_source_key([0], source_id, [source_id])
    store.build()


def _identity_checksum(identity: dict[str, object]) -> int:
    _, source_id, fanout = str(identity["target_id"]).split("-")
    return int(source_id) * _FANOUT + int(fanout)


def _legacy_cursor_work(store: JoinTargetStore) -> tuple[int, int, int, int, int]:
    """Reproduce the removed run-wide identity dict/key set and fetchall pages."""

    target_datatable_id = uuid.uuid4()
    identities = {
        identity_hash: json.loads(identity_json)
        for identity_hash, identity_json in store.connection.execute(
            """
            SELECT identity_hash, any_value(identity_json)
            FROM matched
            WHERE rel_index = 0
            GROUP BY identity_hash
            """
        ).fetchall()
    }
    target_row_keys = {_row_key(target_datatable_id, identity) for identity in identities.values()}
    resolved = checksum = max_buffered = cursor_queries = 0
    for first_row in range(0, _SOURCE_ROWS, join_targets.SOURCE_ROWS_PER_PAGE):
        cursor_queries += 1
        rows = store.connection.execute(
            """
            SELECT row_index, identity_hash
            FROM matched
            WHERE rel_index = 0 AND row_index >= ? AND row_index < ?
            ORDER BY row_index, first_ordinal
            """,
            [first_row, first_row + join_targets.SOURCE_ROWS_PER_PAGE],
        ).fetchall()
        max_buffered = max(max_buffered, len(rows))
        for _row_index, identity_hash in rows:
            resolved += 1
            checksum += _identity_checksum(identities[identity_hash])
    return len(identities) + len(target_row_keys), max_buffered, cursor_queries, resolved, checksum


def _streamed_cursor_work(store: JoinTargetStore) -> tuple[int, int, int, int, int]:
    cursor = store.cursor(0)
    cursor_queries = 0
    execute = store.execute_guarded

    def count_cursor_query(sql: str, parameters=None):
        nonlocal cursor_queries
        if "SELECT matched.row_index" in sql:
            cursor_queries += 1
        return execute(sql, parameters)

    store.execute_guarded = count_cursor_query  # type: ignore[method-assign]
    retained_identities = max(len(batch) for batch in cursor.identity_batches(batch_size=5000))
    resolved = checksum = max_buffered = 0
    for row_index in range(_SOURCE_ROWS):
        for identity, _target in cursor.resolutions(row_index):
            resolved += 1
            checksum += _identity_checksum(identity)
        max_buffered = max(max_buffered, len(cursor._buffer))
    return retained_identities, max_buffered, cursor_queries, resolved, checksum


def _measure_join(mode: str) -> _JoinMeasurement:
    join_targets._DUCKDB_MEMORY_LIMIT = _MEMORY_LIMIT
    rss_sampler = PeakRssSampler()
    rss_sampler.start()
    if _TRACE_MEMORY:
        tracemalloc.start()
    started = perf_counter()
    cpu_started = process_time()
    store = JoinTargetStore({0: _relationship()})
    scratch = store._scratch.name
    stopped = threading.Event()
    peak_spill_bytes = 0

    def sample_spill() -> None:
        nonlocal peak_spill_bytes
        spill_path = os.path.join(scratch, "spill")
        while not stopped.wait(0.05):
            peak_spill_bytes = max(
                peak_spill_bytes,
                sum(
                    os.path.getsize(os.path.join(root, filename))
                    for root, _dirs, files in os.walk(spill_path)
                    for filename in files
                ),
            )

    sampler = threading.Thread(target=sample_spill, daemon=True)
    sampler.start()
    try:
        build_started = perf_counter()
        _populate(store)
        build_seconds = perf_counter() - build_started
        cursor_started = perf_counter()
        result = _legacy_cursor_work(store) if mode == "legacy" else _streamed_cursor_work(store)
        cursor_seconds = perf_counter() - cursor_started
        scratch_bytes = sum(
            os.path.getsize(os.path.join(root, filename))
            for root, _dirs, files in os.walk(scratch)
            for filename in files
        )
        peak_bytes = tracemalloc.get_traced_memory()[1] if _TRACE_MEMORY else 0
    finally:
        stopped.set()
        sampler.join()
        rss_sampler.stop()
        if _TRACE_MEMORY:
            tracemalloc.stop()
        store.close()
    retained, buffered, queries, resolved, checksum = result
    return _JoinMeasurement(
        wall_seconds=perf_counter() - started,
        cpu_seconds=process_time() - cpu_started,
        peak_bytes=peak_bytes,
        peak_rss_bytes=rss_sampler.peak_bytes,
        retained_identities=retained,
        max_buffered_matches=buffered,
        scratch_bytes=scratch_bytes,
        peak_spill_bytes=peak_spill_bytes,
        cursor_queries=queries,
        build_seconds=build_seconds,
        cursor_seconds=cursor_seconds,
        resolved=resolved,
        checksum=checksum,
        scratch_removed=not os.path.exists(scratch),
    )


def _child(mode: str, output: Connection) -> None:
    output.send(_measure_join(mode))
    output.close()


def _isolated(mode: str) -> _JoinMeasurement:
    context = get_context("spawn")
    receiver, sender = context.Pipe(duplex=False)
    process = context.Process(target=_child, args=(mode, sender))
    process.start()
    sender.close()
    result = receiver.recv()
    process.join()
    assert process.exitcode == 0
    return result


def test_streamed_join_cursor_matches_legacy_with_bounded_state() -> None:
    legacy = _isolated("legacy")
    streamed = _isolated("streamed")

    assert streamed.resolved == legacy.resolved == _SOURCE_ROWS * _FANOUT
    assert streamed.checksum == legacy.checksum
    assert streamed.max_buffered_matches <= 1_024
    assert streamed.retained_identities <= 5_000
    assert legacy.retained_identities == _SOURCE_ROWS * _FANOUT * 2
    assert streamed.cursor_queries == 1
    assert streamed.cursor_queries < legacy.cursor_queries
    if _TRACE_MEMORY:
        assert streamed.peak_bytes < legacy.peak_bytes
    assert streamed.scratch_removed and legacy.scratch_removed
    print(
        {
            "source_rows": _SOURCE_ROWS,
            "fanout": _FANOUT,
            "relationship_matches": streamed.resolved,
            "memory_limit": _MEMORY_LIMIT,
            "legacy": legacy,
            "streamed": streamed,
        }
    )
