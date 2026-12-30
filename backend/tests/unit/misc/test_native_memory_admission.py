"""Dedicated Job admission preserves container limits and failed-stage evidence."""

import sys
from pathlib import Path
from types import SimpleNamespace

import pyarrow as pa
import pytest

from backend.core.ops import native_memory
from backend.modules.ontology.tabular_mapping.materialization import native_store
from backend.modules.ontology.tabular_mapping.materialization import resource_budget as rb
from backend.modules.ontology.tabular_mapping.materialization.progress import StageTimings
from backend.tests.support.materialization_native_helpers import native_source

pytestmark = pytest.mark.usefixtures("native_scratch_for_small_tests")


def config(limit=8192):
    return SimpleNamespace(
        materialization_worker_memory_mib=limit,
        materialization_worker_memory_reserve_mib=768,
        worker_processes=1,
        worker_threads=1,
    )


def test_job_allocation_admits_phase_boundary_without_discounting_cache():
    args = dict(
        current_rss_bytes=2657 << 20,
        cgroup_usage_bytes=3600 << 20,
        cgroup_limit_bytes=8192 << 20,
        detect_cgroup_limit=False,
    )
    old = rb.materialization_resource_budget(config=config(4096), **args)
    with pytest.raises(rb.MaterializationMemoryCapacityError):
        old.native_memory_bytes(448 << 20)
    aligned = rb.materialization_resource_budget(config=config(), **args)
    assert aligned.native_memory_bytes(448 << 20) == 1912 << 20
    assert aligned.process_headroom_bytes == 3824 << 20
    assert aligned.diagnostics()["charged_bytes"] == 3600 << 20


@pytest.mark.parametrize("usage,limit", [(7400, 8192), (3300, 4096)])
def test_alignment_still_refuses_pressure_and_smaller_actual_container(usage, limit):
    budget = rb.materialization_resource_budget(
        config=config(),
        current_rss_bytes=2657 << 20,
        cgroup_usage_bytes=usage << 20,
        cgroup_limit_bytes=limit << 20,
        detect_cgroup_limit=False,
    )
    with pytest.raises(rb.MaterializationMemoryCapacityError):
        budget.native_memory_bytes(448 << 20)


@pytest.mark.parametrize("version", [1, 2])
def test_linux_cgroup_file_stats_are_diagnostics_not_free_memory(tmp_path, monkeypatch, version):
    fixture = tmp_path / "memory.stat"
    fixture.write_text(
        "file 3000000000\ninactive_file 2000000000\n"
        if version == 2
        else "total_cache 3000000000\ntotal_inactive_file 2000000000\n"
    )
    read = Path.read_text
    wanted = "/sys/fs/cgroup/memory.stat" if version == 2 else "/sys/fs/cgroup/memory/memory.stat"

    def read_cgroup(path, *args, **kwargs):
        if str(path) == wanted:
            return read(fixture, *args, **kwargs)
        if str(path).startswith("/sys/fs/cgroup"):
            raise FileNotFoundError(path)
        return read(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", read_cgroup)
    budget = rb.materialization_resource_budget(
        config=config(),
        current_rss_bytes=2657 << 20,
        cgroup_usage_bytes=7400 << 20,
        cgroup_limit_bytes=8192 << 20,
    )
    assert budget.cgroup_file_bytes == 3000000000
    assert budget.cgroup_inactive_file_bytes == 2000000000
    assert budget.diagnostics()["charged_bytes"] == 7400 << 20
    with pytest.raises(rb.MaterializationMemoryCapacityError):
        budget.native_memory_bytes(448 << 20)


def test_native_constructor_records_exact_failed_admission_before_duckdb(tmp_path, monkeypatch):
    budget = rb.materialization_resource_budget(
        config=config(),
        current_rss_bytes=2657 << 20,
        cgroup_usage_bytes=7400 << 20,
        cgroup_limit_bytes=8192 << 20,
        detect_cgroup_limit=False,
    )
    monkeypatch.setattr(native_store, "materialization_resource_budget", lambda: budget)
    rows = native_source(pa.table({"id": [1]}))
    timings = StageTimings()
    rows._stage_timings = timings
    with pytest.raises(native_store.NativeReductionCapacityError) as exc:
        native_store.NativeReductionStore(rows, ["id"])
    assert exc.value.diagnostics == budget.diagnostics()
    assert (
        timings.item_counts["runtime.native_memory_admission_configured_limit_bytes"] == 8192 << 20
    )
    assert timings.item_counts["runtime.native_memory_admission_headroom_bytes"] == 24 << 20
    assert all(isinstance(value, int) for value in timings.item_counts.values())


def test_store_releases_freed_memory_before_admission_and_after_teardown(monkeypatch):
    events = []
    monkeypatch.setattr(native_store, "release_native_memory", lambda: events.append("release"))
    real_budget = native_store.materialization_resource_budget

    def budget():
        events.append("admit")
        return real_budget()

    monkeypatch.setattr(native_store, "materialization_resource_budget", budget)
    with native_store.NativeReductionStore(
        native_source(pa.table({"id": [1, 2]})), ["id"], disk_backed=True
    ) as store:
        store.execute("SELECT count(*) FROM lodge_source")
    # The constructor admits twice; each admission measures after a release.
    assert events == ["release", "admit", "release", "admit", "release"]


def test_release_returns_arrow_and_glibc_free_pages(monkeypatch):
    calls = []
    pool = SimpleNamespace(release_unused=lambda: calls.append("arrow"))
    monkeypatch.setitem(sys.modules, "pyarrow", SimpleNamespace(default_memory_pool=lambda: pool))
    monkeypatch.setattr(native_memory, "_MALLOC_TRIM", lambda pad: calls.append(("trim", pad)))
    native_memory.release_native_memory()
    assert calls == ["arrow", ("trim", 0)]

    monkeypatch.setattr(native_memory, "_MALLOC_TRIM", None)
    native_memory.release_native_memory()
    assert calls == ["arrow", ("trim", 0), "arrow"]


@pytest.mark.skipif(native_memory._MALLOC_TRIM is None, reason="glibc malloc_trim unavailable")
def test_glibc_trim_returns_fragmented_heap_pages_to_the_kernel():
    # 64 KiB blocks stay under glibc's mmap threshold, so they come from the
    # heap; keeping every 16th alive pins the holes that free() alone never
    # returns, which is how an idle worker kept gigabytes after a job.
    blocks = [bytearray(64 * 1024) for _ in range(4096)]
    kept = blocks[::16]
    del blocks
    before = rb.current_process_rss_bytes()
    native_memory.release_native_memory()
    assert before - rb.current_process_rss_bytes() > 128 << 20
    assert len(kept) == 256


@pytest.mark.parametrize(
    "usage,threads,limit,busy",
    [
        (1500, 4, 2048, True),  # other jobs hold it; this run's share would do
        (1500, 1, 2048, False),  # the only job there: nothing will be given back
        (1500, 16, 2048, False),  # a share too small for any run
    ],
)
def test_only_memory_held_by_other_jobs_is_worth_waiting_for(usage, threads, limit, busy):
    shared = config(limit)
    shared.worker_threads = threads
    budget = rb.materialization_resource_budget(
        config=shared,
        current_rss_bytes=usage << 20,
        cgroup_usage_bytes=usage << 20,
        cgroup_limit_bytes=limit << 20,
        detect_cgroup_limit=False,
    )
    refused = native_store.NativeReductionCapacityError("small", **budget.diagnostics())
    wrapped = native_store.NativeReductionCapacityError("latest-row reduction")
    wrapped.__cause__ = refused

    assert rb.is_worker_memory_busy(wrapped) is busy
    assert not rb.is_worker_memory_busy(native_store.NativeReductionCapacityError("disk full"))
