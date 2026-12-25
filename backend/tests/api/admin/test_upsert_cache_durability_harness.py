"""Durability + speed proof harness for the upsert key-index cache.

Simulates the streaming-connector
workload (many upsert commits into one growing table) and verifies the
merged table state is EXACTLY the reference state under cache eviction,
cold restarts, interleaved compaction, duplicate keys, and cross-table
concurrency — with the cache both enabled and disabled.
"""

from __future__ import annotations

import random
import threading
import time
import uuid

import pandas as pd
import pytest
from sqlmodel import Session

from backend.core.tables.duckdb import query_datatable
from backend.core.tables.transactions import commit_snapshot, commit_upsert
from backend.core.tables.transactions import upserts as upserts_module
from backend.core.tables.transactions.compaction import compact_datatable
from backend.core.tables.transactions.upsert_key_cache import (
    FileKeyIndexCache,
    file_key_index_cache,
)
from backend.models.projects.projects import Project
from backend.tests.api.tabular.table_transaction_test_helpers import make_datatable

pytestmark = pytest.mark.integration

SCHEMA = [{"name": "id", "type": "BIGINT"}, {"name": "value", "type": "BIGINT"}]


def _make_table(db_session: Session, project: Project, suffix: str):
    dt = make_datatable(project, suffix)
    dt.columns = SCHEMA
    dt.pk_columns = ["id"]
    db_session.add(dt)
    db_session.commit()
    return dt


def _run_workload(
    db_session: Session,
    dt,
    *,
    batches: int,
    batch_rows: int,
    seed: int,
    compact_every: int | None = None,
    clear_cache_each_batch: bool = False,
) -> tuple[dict[int, int], list[float]]:
    rng = random.Random(seed)
    reference: dict[int, int] = {}

    seed_ids = list(range(batch_rows))
    seed_vals = [rng.randrange(1_000_000) for _ in seed_ids]
    commit_snapshot(
        db_session,
        datatable_id=dt.id,
        df=pd.DataFrame({"id": seed_ids, "value": seed_vals}),
        schema_snapshot=SCHEMA,
        idempotency_key=f"seed-{dt.id}",
    )
    db_session.commit()
    reference.update(zip(seed_ids, seed_vals))

    next_new_id = batch_rows
    timings: list[float] = []
    for batch in range(batches):
        if clear_cache_each_batch:
            file_key_index_cache.clear()
        overlap = rng.sample(sorted(reference), batch_rows // 2)
        fresh = list(range(next_new_id, next_new_id + batch_rows - len(overlap)))
        next_new_id += len(fresh)
        ids = overlap + fresh
        # ids are unique per batch by construction (overlap samples distinct
        # existing keys, fresh continues past the highest id), mirroring the
        # connector's per-batch frames, which dedupe on the primary key.
        vals = [rng.randrange(1_000_000) for _ in ids]
        started = time.perf_counter()
        commit_upsert(
            db_session,
            datatable_id=dt.id,
            df=pd.DataFrame({"id": ids, "value": vals}),
            schema_snapshot=SCHEMA,
            idempotency_key=f"batch-{dt.id}-{batch}",
            key_columns=["id"],
        )
        db_session.commit()
        timings.append(time.perf_counter() - started)
        reference.update(zip(ids, vals))

        if compact_every and (batch + 1) % compact_every == 0:
            compact_datatable(db_session, datatable_id=dt.id)
            db_session.commit()
    return reference, timings


def _assert_table_equals(db_session: Session, dt, reference: dict[int, int]) -> None:
    result = query_datatable(db_session, dt, "select id, value from dt")
    actual = {row["id"]: row["value"] for row in result.rows}
    assert len(result.rows) == len(reference), (
        f"row count {len(result.rows)} != reference {len(reference)}"
    )
    assert actual == reference


def test_streaming_workload_exact_state_with_cache(
    db_session: Session, project: Project
) -> None:
    file_key_index_cache.clear()
    dt = _make_table(db_session, project, "dur_cache")
    reference, timings = _run_workload(
        db_session, dt, batches=40, batch_rows=2_000, seed=1
    )
    _assert_table_equals(db_session, dt, reference)
    print(f"\ncache ON  per-batch seconds: {[round(t, 2) for t in timings]}")


def test_streaming_workload_exact_state_without_cache(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _NullCache:
        def get(self, *_a):
            return None

        def put(self, *_a):
            return None

    monkeypatch.setattr(upserts_module, "file_key_index_cache", _NullCache())
    dt = _make_table(db_session, project, "dur_nocache")
    reference, timings = _run_workload(
        db_session, dt, batches=40, batch_rows=2_000, seed=1
    )
    _assert_table_equals(db_session, dt, reference)
    print(f"\ncache OFF per-batch seconds: {[round(t, 2) for t in timings]}")


def test_exact_state_under_eviction_pressure(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A cache that can hold barely one file's keys forces constant eviction
    # and re-decode; results must not change.
    monkeypatch.setattr(
        upserts_module, "file_key_index_cache", FileKeyIndexCache(max_rows=6_000)
    )
    dt = _make_table(db_session, project, "dur_evict")
    reference, _ = _run_workload(db_session, dt, batches=8, batch_rows=4_000, seed=2)
    _assert_table_equals(db_session, dt, reference)


def test_exact_state_across_cold_restarts(db_session: Session, project: Project) -> None:
    # clear() before every commit simulates worker restarts mid-sync.
    file_key_index_cache.clear()
    dt = _make_table(db_session, project, "dur_cold")
    reference, _ = _run_workload(
        db_session, dt, batches=8, batch_rows=4_000, seed=3, clear_cache_each_batch=True
    )
    _assert_table_equals(db_session, dt, reference)


def test_exact_state_with_interleaved_compaction(
    db_session: Session, project: Project
) -> None:
    # Compaction ends every active file and registers a new one while the
    # cache still holds indexes for the ended files; the fresh active-file
    # list must make those cache entries irrelevant.
    file_key_index_cache.clear()
    dt = _make_table(db_session, project, "dur_compact")
    reference, _ = _run_workload(
        db_session, dt, batches=9, batch_rows=4_000, seed=4, compact_every=3
    )
    _assert_table_equals(db_session, dt, reference)


def test_cache_container_correct_under_concurrent_hammering() -> None:
    """Threads sharing the cache must always read back exact indexes.

    Cross-table interference through the cache is structurally impossible
    (file ids are unique), so the concurrency obligation is on the locked
    container: gets, puts, and evictions racing across threads must never
    corrupt an entry or return another file's index.
    """
    from backend.core.tables.transactions.upsert_key_cache import build_file_key_index

    cache = FileKeyIndexCache(max_rows=50_000)
    errors: list[BaseException] = []

    def work(worker: int) -> None:
        rng = random.Random(worker)
        try:
            file_ids = [uuid.uuid4() for _ in range(40)]
            expected = {}
            for fid in file_ids:
                keys = [f"{worker}-{fid.hex[:6]}-{i}" for i in range(500)]
                expected[fid] = keys
                cache.put(fid, ("id",), build_file_key_index([keys]))
            for _ in range(2_000):
                fid = rng.choice(file_ids)
                index = cache.get(fid, ("id",))
                if index is None:
                    # evicted under pressure; rebuild like the real caller
                    cache.put(fid, ("id",), build_file_key_index([expected[fid]]))
                    continue
                probe = rng.randrange(500)
                assert index.positions_for({expected[fid][probe]}) == [probe]
                assert index.positions_for({f"other-{probe}"}) == []
        except BaseException as exc:  # noqa: BLE001 - surfaced below
            errors.append(exc)

    threads = [threading.Thread(target=work, args=(w,)) for w in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors, errors
