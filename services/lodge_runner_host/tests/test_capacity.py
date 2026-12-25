"""A shared GPU stays unclaimed while another workload owns it."""

from __future__ import annotations

import fcntl
import subprocess
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from lodge_runner_host.capacity import CapacityError, reserve_capacity, serving_gpu_available
from lodge_runner_host.config import ConfigError
from lodge_runner_host.tests.fakes import FakeLodge, make_config, run_host


def test_shared_lock_is_held_only_inside_the_capacity_reservation(tmp_path: Path):
    config = replace(make_config(tmp_path), gpu_lock_file=tmp_path / "gpu.lock")
    with reserve_capacity(config) as first:
        assert first
        with reserve_capacity(config) as second:
            assert not second
    with reserve_capacity(config) as released:
        assert released


@pytest.mark.parametrize(
    "free, available", [("32000\n", True), ("10000\n", False), ("32000\n10000\n", False)]
)
def test_gpu_memory_check_respects_other_workloads(monkeypatch, tmp_path, free, available):
    config = replace(
        make_config(tmp_path), gpu_lock_file=tmp_path / "gpu.lock", min_free_gpu_memory_mib=28000
    )
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: SimpleNamespace(stdout=free))
    with reserve_capacity(config) as ready:
        assert ready is available


def test_failed_gpu_probe_does_not_claim_work(monkeypatch, tmp_path):
    config = replace(
        make_config(tmp_path), gpu_lock_file=tmp_path / "gpu.lock", min_free_gpu_memory_mib=28000
    )
    monkeypatch.setattr(
        subprocess, "run", lambda *args, **kwargs: SimpleNamespace(stdout="not a memory count")
    )
    with pytest.raises(CapacityError, match="no work claimed"):
        with reserve_capacity(config):
            pytest.fail("Invalid GPU report must not permit a claim")
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: SimpleNamespace(stdout="32000"))
    with reserve_capacity(config) as ready:
        assert ready


def test_busy_host_reports_presence_without_claiming_or_starting_a_job(fake: FakeLodge, tmp_path):
    lock_path = tmp_path / "gpu.lock"
    with lock_path.open("a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert run_host(fake, tmp_path / "work", gpu_lock_file=lock_path) == 0
    assert fake.claim_bodies[0]["available"] is False
    assert fake.completes == []


def test_memory_guard_requires_a_shared_lock(tmp_path):
    with pytest.raises(ConfigError, match="requires --gpu-lock-file"):
        replace(make_config(tmp_path), min_free_gpu_memory_mib=28000)


def test_unavailable_host_rejects_work_from_an_older_server(fake: FakeLodge, tmp_path, monkeypatch):
    from lodge_runner_host.job import JobRunner

    started = []
    monkeypatch.setattr(JobRunner, "run", lambda self, body: started.append(body))
    # An older server can ignore the new field and incorrectly return a claim.
    fake.claim_responses.append({"run_id": "must-not-start"})
    lock_path = tmp_path / "gpu.lock"
    with lock_path.open("a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert run_host(fake, tmp_path / "work", gpu_lock_file=lock_path) == 1
    assert fake.claim_bodies[0]["available"] is False
    assert fake.completes == []
    assert started == []


def test_capacity_lock_releases_when_job_raises(tmp_path):
    config = replace(make_config(tmp_path), gpu_lock_file=tmp_path / "gpu.lock")
    with pytest.raises(RuntimeError, match="job failed"):
        with reserve_capacity(config) as ready:
            assert ready
            raise RuntimeError("job failed")
    with reserve_capacity(config) as ready:
        assert ready


@pytest.mark.parametrize("foreign", [False, True])
def test_serving_capacity_requires_owned_lock_and_excludes_foreign_gpu_work(
    tmp_path, monkeypatch, foreign
):
    import os

    lock = tmp_path / "gpu.lock"
    lock.touch()
    stat = lock.stat()
    device = f"{os.major(stat.st_dev):02x}:{os.minor(stat.st_dev):02x}"
    lock_text = f"1: FLOCK ADVISORY WRITE 4200 {device}:{stat.st_ino} 0 EOF\n"
    original = Path.read_text

    def read(path, *args, **kwargs):
        if str(path) == "/proc/locks":
            return lock_text
        if str(path) == "/proc/4201/stat":
            return "4201 (model worker) S 4200 0 0"
        if str(path) == "/proc/4300/stat":
            return "4300 (foreign worker) S 1 0 0"
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", read)

    def command(args, **kwargs):
        if args[0] == "ss":
            return SimpleNamespace(stdout='LISTEN127.0.0.1:8017 users:(("python",pid=4200,fd=7))')
        return SimpleNamespace(stdout="4201\n4300\n" if foreign else "4201\n")

    monkeypatch.setattr(subprocess, "run", command)
    assert serving_gpu_available("http://127.0.0.1:8017", lock) is not foreign
    lock_text = lock_text.replace("WRITE 4200", "WRITE 9999")
    assert not serving_gpu_available("http://127.0.0.1:8017", lock)
