"""Native reduction-store capacity, cancellation, and cleanup contracts."""

from __future__ import annotations

import json
import multiprocessing
import os
import signal
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pyarrow as pa
import pytest

from backend.modules.ontology.tabular_mapping.materialization.native_store import (
    NativeReductionCapacityError,
    NativeReductionStore,
)
from backend.modules.ontology.tabular_mapping.materialization.resource_budget import (
    MaterializationMemoryCapacityError,
    MaterializationResourceBudget,
    materialization_resource_budget,
)
from backend.modules.ontology.tabular_mapping.materialization.row_source import RowSource
from backend.tests.support.materialization_native_helpers import native_source as _native_source

pytestmark = pytest.mark.usefixtures("native_scratch_for_small_tests")


def _hold_native_store(parent: str, ready: object, release: object) -> None:
    from backend.modules.ontology.tabular_mapping.materialization import native_store

    native_store._MIN_SCRATCH_BYTES = 64 << 20
    native_store._FREE_SPACE_RESERVE_BYTES = 64 << 20
    tempfile.tempdir = parent
    store = NativeReductionStore(
        _native_source(pa.table({"id": [1, 2]})),
        ["id"],
        materialize=False,
        disk_backed=True,
    )
    ready.put(store._reservation.token)
    release.wait(15)
    store.close()


def test_native_store_constructor_failure_cleans_scratch(tmp_path, monkeypatch) -> None:
    from backend.modules.ontology.tabular_mapping.materialization import native_store

    created = []
    real_temporary_directory = native_store.tempfile.TemporaryDirectory

    def _temporary_directory(*args, **kwargs):
        scratch = real_temporary_directory(*args, dir=tmp_path, **kwargs)
        created.append(scratch.name)
        return scratch

    monkeypatch.setattr(native_store.tempfile, "TemporaryDirectory", _temporary_directory)
    bad_source = RowSource(
        count=2,
        columns=["id"],
        factory=lambda: iter(()),
        arrow_columns_factory=lambda _columns: iter(
            [pa.table({"id": [1]}), pa.table({"id": ["wrong-schema"]})]
        ),
    )
    with pytest.raises(Exception):
        NativeReductionStore(bad_source, ["id"])
    assert created
    assert all(not Path(path).exists() for path in created)


def test_row_source_close_is_idempotent() -> None:
    closes = []
    source = RowSource(count=0, factory=lambda: iter(()), close=lambda: closes.append(True))
    source.close()
    source.close()
    assert closes == [True]


def test_native_store_close_is_idempotent() -> None:
    table = pa.table({"id": [1]})
    store = NativeReductionStore(_native_source(table), ["id"])
    store.close()


def test_native_store_close_cleans_scratch_after_connection_errors() -> None:
    class BrokenConnection:
        def __init__(self) -> None:
            self.closed = False

        def close(self) -> None:
            self.closed = True
            raise RuntimeError("close failed")

    store = NativeReductionStore(
        _native_source(pa.table({"id": [1]})), ["id"], disk_backed=True
    )
    scratch = Path(store._scratch.name)
    store._con.close()
    main = BrokenConnection()
    additional = BrokenConnection()
    store._con = main
    store._connections = [additional]

    with pytest.raises(RuntimeError, match="close failed"):
        store.close()

    assert main.closed and additional.closed
    assert not scratch.exists()
    store.close()
    store.close()


def test_native_store_fails_before_query_without_free_space_and_cleans_scratch(
    tmp_path, monkeypatch
) -> None:
    from backend.modules.ontology.tabular_mapping.materialization import native_store

    created: list[Path] = []
    real_temporary_directory = native_store.tempfile.TemporaryDirectory

    def _temporary_directory(*args, **kwargs):
        scratch = real_temporary_directory(*args, dir=tmp_path, **kwargs)
        created.append(Path(scratch.name))
        return scratch

    monkeypatch.setattr(native_store.tempfile, "TemporaryDirectory", _temporary_directory)
    monkeypatch.setattr(
        native_store.shutil,
        "disk_usage",
        lambda _path: SimpleNamespace(total=10, used=9, free=1),
    )
    with pytest.raises(NativeReductionCapacityError, match="minimum scratch capacity"):
        NativeReductionStore(_native_source(pa.table({"id": [1]})), ["id"])
    assert created and all(not path.exists() for path in created)


def test_native_store_enforces_total_scratch_cap_and_cleans(tmp_path, monkeypatch) -> None:
    from backend.modules.ontology.tabular_mapping.materialization import native_store

    created: list[Path] = []
    real_temporary_directory = native_store.tempfile.TemporaryDirectory

    def _temporary_directory(*args, **kwargs):
        scratch = real_temporary_directory(*args, dir=tmp_path, **kwargs)
        created.append(Path(scratch.name))
        return scratch

    monkeypatch.setattr(native_store.tempfile, "TemporaryDirectory", _temporary_directory)
    store = NativeReductionStore(_native_source(pa.table({"id": [1]})), ["id"])
    monkeypatch.setattr(
        native_store, "_directory_bytes", lambda _path: store._scratch_limit_bytes + 1
    )
    try:
        with pytest.raises(NativeReductionCapacityError, match="bounded capacity"):
            store.execute("SELECT 1")
    finally:
        store.close()
    assert created and all(not path.exists() for path in created)


def test_native_store_interrupts_long_query_on_cancellation() -> None:
    class Cancelled(RuntimeError):
        pass

    cancel = False

    def _probe() -> None:
        monitor = native_store.threading.current_thread().name == "materialization-native-monitor"
        if cancel and monitor:
            raise Cancelled("cancel requested")

    from backend.modules.ontology.tabular_mapping.materialization import native_store

    table = pa.table({"id": [1]})
    source = RowSource(
        count=1,
        columns=["id"],
        factory=lambda: iter(table.to_pylist()),
        arrow_columns_factory=lambda columns: iter([table.select(columns)]),
        probe=_probe,
    )
    with NativeReductionStore(source, ["id"]) as store:
        cancel = True
        with pytest.raises(Cancelled, match="cancel requested"):
            store.execute("SELECT sum(i) FROM range(10000000000) AS values(i)")


def test_native_store_rethrows_probe_failure_when_interrupt_races_query() -> None:
    class Cancelled(RuntimeError):
        pass

    for _attempt in range(3):
        probes = 0
        armed = False

        def _probe() -> None:
            nonlocal probes
            probes += 1
            if armed and probes >= 2:
                raise Cancelled("cancel requested")

        source = RowSource(
            count=1,
            columns=["id"],
            factory=lambda: iter([{"id": 1}]),
            arrow_columns_factory=lambda _columns: iter([pa.table({"id": [1]})]),
            probe=_probe,
        )
        with NativeReductionStore(source, ["id"]) as store:
            armed = True
            with pytest.raises(Cancelled, match="cancel requested"):
                store.execute("SELECT sum(i) FROM range(10000000000) AS values(i)")


def test_native_store_removes_unlocked_sigkill_orphan(tmp_path, monkeypatch) -> None:
    from backend.modules.ontology.tabular_mapping.materialization import native_store

    orphan = tmp_path / "lodge-native-reductions-dead-worker"
    orphan.mkdir()
    (orphan / ".owner.lock").touch()
    old = native_store.time.time() - native_store._ORPHAN_MIN_AGE_SECONDS - 1
    native_store.os.utime(orphan, (old, old))
    real_temporary_directory = native_store.tempfile.TemporaryDirectory

    def _temporary_directory(*args, **kwargs):
        return real_temporary_directory(*args, dir=tmp_path, **kwargs)

    monkeypatch.setattr(native_store.tempfile, "TemporaryDirectory", _temporary_directory)
    with NativeReductionStore(_native_source(pa.table({"id": [1]})), ["id"]):
        assert not orphan.exists()


def test_sigkill_native_store_is_reclaimable_by_next_native_store(tmp_path: Path) -> None:
    context = multiprocessing.get_context("spawn")
    ready = context.Queue()
    release = context.Event()
    process = context.Process(
        target=_hold_native_store,
        args=(str(tmp_path), ready, release),
    )
    process.start()
    dead_token = ready.get(timeout=15)
    os.kill(process.pid, signal.SIGKILL)
    process.join(timeout=15)
    assert process.exitcode == -signal.SIGKILL

    previous_tempdir = tempfile.tempdir
    tempfile.tempdir = str(tmp_path)
    try:
        replacement = NativeReductionStore(
            _native_source(pa.table({"id": [1, 2]})),
            ["id"],
            materialize=False,
            disk_backed=True,
        )
        try:
            registry = json.loads(
                (tmp_path / ".lodge-native-scratch-reservations.json").read_text()
            )
            assert dead_token not in registry
            assert replacement._reservation.token in registry
        finally:
            replacement.close()
    finally:
        tempfile.tempdir = previous_tempdir


def test_resource_budget_divides_worker_ceiling_across_concurrent_jobs() -> None:
    config = SimpleNamespace(
        materialization_worker_memory_mib=4096,
        materialization_worker_memory_reserve_mib=768,
        worker_processes=2,
        worker_threads=4,
    )
    budget = materialization_resource_budget(
        config=config, current_rss_bytes=600 << 20, detect_cgroup_limit=False
    )

    assert budget.concurrent_jobs == 8
    assert budget.per_job_limit_bytes == 416 << 20
    assert budget.process_headroom_bytes == 2728 << 20
    assert budget.admitted_incremental_bytes == 416 << 20
    assert budget.admits(416 << 20)
    assert not budget.admits((416 << 20) + 1)


def test_resource_budget_honors_current_process_headroom() -> None:
    config = SimpleNamespace(
        materialization_worker_memory_mib=8192,
        materialization_worker_memory_reserve_mib=1024,
        worker_processes=1,
        worker_threads=1,
    )
    budget = materialization_resource_budget(
        config=config, current_rss_bytes=7 << 30, detect_cgroup_limit=False
    )

    assert budget.per_job_limit_bytes == 7 << 30
    assert budget.process_headroom_bytes == 0
    assert not budget.admits(1)


def test_resource_budget_never_exceeds_detected_container_limit() -> None:
    config = SimpleNamespace(
        materialization_worker_memory_mib=8192,
        materialization_worker_memory_reserve_mib=1024,
        worker_processes=1,
        worker_threads=1,
    )
    budget = materialization_resource_budget(
        config=config, current_rss_bytes=512 << 20, cgroup_limit_bytes=4 << 30
    )

    assert budget.configured_worker_limit_bytes == 8 << 30
    assert budget.detected_cgroup_limit_bytes == 4 << 30
    assert budget.worker_limit_bytes == 4 << 30
    assert budget.per_job_limit_bytes == 3 << 30
    assert budget.process_headroom_bytes == 2560 << 20


def test_resource_budget_charges_live_cgroup_usage_from_sibling_processes() -> None:
    config = SimpleNamespace(
        materialization_worker_memory_mib=8192,
        materialization_worker_memory_reserve_mib=1024,
        worker_processes=1,
        worker_threads=2,
    )
    budget = materialization_resource_budget(
        config=config,
        current_rss_bytes=512 << 20,
        cgroup_limit_bytes=8 << 30,
        cgroup_usage_bytes=6 << 30,
    )
    assert budget.current_cgroup_usage_bytes == 6 << 30
    assert budget.process_headroom_bytes == 1 << 30
    assert budget.admitted_incremental_bytes == 1 << 30


def _budget(
    *,
    worker_memory_mib: int = 4096,
    reserve_mib: int = 768,
    processes: int = 1,
    threads: int = 1,
    rss_bytes: int = 512 << 20,
    cgroup_limit_bytes: int | None = None,
) -> MaterializationResourceBudget:
    config = SimpleNamespace(
        materialization_worker_memory_mib=worker_memory_mib,
        materialization_worker_memory_reserve_mib=reserve_mib,
        worker_processes=processes,
        worker_threads=threads,
    )
    return materialization_resource_budget(
        config=config,
        current_rss_bytes=rss_bytes,
        cgroup_limit_bytes=cgroup_limit_bytes,
        cgroup_usage_bytes=0,
        detect_cgroup_limit=False,
    )


def test_native_memory_scales_past_the_configured_floor_on_a_large_container() -> None:
    """A 4 CPU / 8 GiB job must not pin DuckDB to the 448 MiB default."""

    budget = _budget(cgroup_limit_bytes=8 << 30)

    # min(4096, 8192) - 768 reserve = 3328 MiB per job; headroom is
    # 4096 - 768 - 512 RSS = 2816 MiB, so 2816 MiB is admitted and DuckDB
    # gets half of it while the Python/Arrow side keeps the other half.
    assert budget.worker_limit_bytes == 4096 << 20
    assert budget.per_job_limit_bytes == 3328 << 20
    assert budget.admitted_incremental_bytes == 2816 << 20
    assert budget.native_memory_bytes(448 << 20) == 1408 << 20


def test_native_memory_keeps_the_configured_value_as_a_floor() -> None:
    budget = _budget(worker_memory_mib=1600, reserve_mib=768, rss_bytes=64 << 20)

    # 1600 - 768 - 64 = 768 MiB admitted; half is 384 MiB, below the floor.
    assert budget.admitted_incremental_bytes == 768 << 20
    assert budget.native_memory_bytes(448 << 20) == 448 << 20


def test_native_memory_never_exceeds_the_admitted_allowance() -> None:
    budget = _budget(worker_memory_mib=1024, reserve_mib=768, rss_bytes=0)

    assert budget.admitted_incremental_bytes == 256 << 20
    assert budget.native_memory_bytes(448 << 20) == 256 << 20


def test_native_memory_below_the_minimum_still_raises() -> None:
    budget = _budget(worker_memory_mib=1024, reserve_mib=896, rss_bytes=0)

    assert budget.admitted_incremental_bytes == 128 << 20
    assert budget.native_memory_bytes(448 << 20) == 128 << 20

    starved = _budget(worker_memory_mib=1024, reserve_mib=1000, rss_bytes=0)
    assert starved.admitted_incremental_bytes < 128 << 20
    with pytest.raises(MaterializationMemoryCapacityError, match="128 MiB"):
        starved.native_memory_bytes(448 << 20)


def test_native_store_estimates_actual_encoded_width() -> None:
    payload = [bytes([index % 251]) * 8192 for index in range(100)]
    table = pa.table({"id": range(100), "payload": payload})
    source = _native_source(table)
    with NativeReductionStore(source, ["id"], materialize=False) as store:
        estimate = store.estimate_projected_bytes(source, ["id", "payload"])
    assert estimate.sampled_rows == 100
    assert estimate.sampled_bytes == table.nbytes
    assert estimate.estimated_encoded_bytes == table.nbytes


def test_nested_8kib_payload_is_rejected_from_actual_encoded_width() -> None:
    payload_type = pa.struct([pa.field("evidence", pa.binary())])
    payload = [{"evidence": bytes([index % 251]) * 8192} for index in range(64)]
    table = pa.table(
        {
            "id": range(64),
            "payload": pa.array(payload, type=payload_type),
        }
    )
    source = _native_source(table)
    with NativeReductionStore(source, ["id"], materialize=False) as store:
        estimate = store.estimate_projected_bytes(source, ["id", "payload"])
        store._scratch_limit_bytes = estimate.estimated_encoded_bytes * 2
        with pytest.raises(NativeReductionCapacityError, match="encoded input"):
            store.require_projected_source_fit(source, ["id", "payload"])
