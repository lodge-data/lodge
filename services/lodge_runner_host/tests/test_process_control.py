"""Cancellation, lease loss, timeouts, exit codes, and shutdown of the entrypoint."""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Any

import httpx
import pytest

from lodge_runner_host.tests.fakes import (
    BUNDLE_URL,
    TABLE_URL,
    VIDEO_URL,
    Blob,
    FakeLodge,
    bundle_files,
    make_claim,
    make_tar_gz,
    run_host,
)


def _pid_gone(pid: int, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.05)
    return False


def _setup(fake: FakeLodge, tmp_path: Path, mode: str, **claim_args: Any) -> tuple[dict, Path]:
    bundle = make_tar_gz(bundle_files())
    fake.blobs[BUNDLE_URL] = Blob(bundle)
    fake.blobs[VIDEO_URL] = Blob(b"video-bytes")
    fake.blobs[TABLE_URL] = Blob(b"table-bytes")
    probe = tmp_path / "probe.json"
    claim = make_claim(
        bundle=bundle,
        video=b"video-bytes",
        table=b"table-bytes",
        params={"mode": mode, "probe": str(probe)},
        **claim_args,
    )
    fake.claim_responses.append(claim)
    return claim, probe


def _assert_tree_killed(probe: Path) -> None:
    record = json.loads(probe.read_text())
    assert _pid_gone(record["pid"]), "entrypoint still running"
    assert _pid_gone(record["grandchild"]), "grandchild still running"


def test_cancel_requested_kills_process_group(fake: FakeLodge, tmp_path: Path) -> None:
    _, probe = _setup(fake, tmp_path, "hang")
    fake.heartbeat_status = lambda body: httpx.Response(
        200, json={"cancel_requested": probe.exists(), "lease_expires_at": "x"}
    )

    assert run_host(fake, tmp_path / "work") == 0

    _assert_tree_killed(probe)
    assert len(fake.completes) == 1
    assert fake.completes[0]["status"] == "cancelled"
    assert fake.completes[0]["error_message"] == "cancelled at the request of Lodge"
    assert set(fake.uploads) <= {"run.log"}
    assert list((tmp_path / "work" / "runs").iterdir()) == []


@pytest.mark.parametrize("status", [409, 404])
def test_lease_lost_kills_without_completing(fake: FakeLodge, tmp_path: Path, status: int) -> None:
    _, probe = _setup(fake, tmp_path, "hang")

    def respond(body: dict[str, Any]) -> httpx.Response:
        if probe.exists():
            return httpx.Response(
                status, json={"detail": {"code": "lease_lost", "message": "lease expired"}}
            )
        return httpx.Response(200, json={"cancel_requested": False, "lease_expires_at": "x"})

    fake.heartbeat_status = respond

    assert run_host(fake, tmp_path / "work") == 0

    _assert_tree_killed(probe)
    assert fake.completes == []
    assert set(fake.uploads) <= {"run.log"}
    assert list((tmp_path / "work" / "runs").iterdir()) == []


def test_lease_lost_during_download_stops_without_completing(
    fake: FakeLodge, tmp_path: Path
) -> None:
    _, probe = _setup(fake, tmp_path, "ok")
    fake.heartbeat_status = lambda body: httpx.Response(
        409, json={"detail": {"code": "run_finished"}}
    )

    assert run_host(fake, tmp_path / "work") == 0

    assert not probe.exists()
    assert fake.completes == []


def test_max_runtime_exceeded_fails(fake: FakeLodge, tmp_path: Path) -> None:
    _, probe = _setup(fake, tmp_path, "hang", max_runtime=1)

    assert run_host(fake, tmp_path / "work") == 0

    _assert_tree_killed(probe)
    assert fake.completes[0]["status"] == "failed"
    assert fake.completes[0]["error_message"] == "exceeded max runtime of 1 seconds"


def test_sigterm_ignored_escalates_to_sigkill(fake: FakeLodge, tmp_path: Path) -> None:
    _, probe = _setup(fake, tmp_path, "ignore_term", max_runtime=0.5)
    started = time.monotonic()

    assert run_host(fake, tmp_path / "work", terminate_grace_seconds=0.5) == 0

    _assert_tree_killed(probe)
    assert time.monotonic() - started < 15
    assert fake.completes[0]["error_message"] == "exceeded max runtime of 0.5 seconds"


def test_nonzero_exit_reports_stderr_tail(fake: FakeLodge, tmp_path: Path) -> None:
    _setup(fake, tmp_path, "fail")

    assert run_host(fake, tmp_path / "work") == 0

    complete = fake.completes[0]
    assert complete["status"] == "failed"
    message = complete["error_message"]
    assert message.startswith("entrypoint exited with code 3\nlast 50 lines of stderr:\n")
    lines = message.split("\n")[2:]
    assert lines == [f"stderr line {index}" for index in range(10, 60)]


def test_missing_predictions_fails(fake: FakeLodge, tmp_path: Path) -> None:
    _setup(fake, tmp_path, "no_output")

    assert run_host(fake, tmp_path / "work") == 0

    assert fake.completes[0]["status"] == "failed"
    assert "did not write predictions.parquet" in fake.completes[0]["error_message"]


def test_symlinked_predictions_are_not_uploaded(fake: FakeLodge, tmp_path: Path) -> None:
    _setup(fake, tmp_path, "symlink_output")

    assert run_host(fake, tmp_path / "work") == 0

    assert set(fake.uploads) <= {"run.log"}
    assert "must be a regular file" in fake.completes[0]["error_message"]


def test_host_shutdown_terminates_run_and_fails_it(fake: FakeLodge, tmp_path: Path) -> None:
    _, probe = _setup(fake, tmp_path, "hang")
    shutdown = threading.Event()

    def trigger() -> None:
        deadline = time.monotonic() + 20
        while not probe.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        shutdown.set()

    thread = threading.Thread(target=trigger)
    thread.start()
    code = run_host(fake, tmp_path / "work", shutdown=shutdown, once=False)
    thread.join()

    assert code == 0
    _assert_tree_killed(probe)
    assert len(fake.completes) == 1
    assert fake.completes[0]["status"] == "failed"
    assert fake.completes[0]["error_message"] == "runner host shutting down"
    assert len(fake.claim_bodies) == 1


def test_upload_lease_lost_does_not_complete(fake: FakeLodge, tmp_path: Path) -> None:
    _setup(fake, tmp_path, "ok")
    original = fake.handle

    def handle(request: httpx.Request) -> httpx.Response:
        if "/outputs/" in request.url.path:
            return httpx.Response(409, json={"detail": {"code": "lease_lost", "message": "x"}})
        return original(request)

    fake.handle = handle  # type: ignore[method-assign]

    assert run_host(fake, tmp_path / "work") == 0
    assert fake.completes == []


def test_upload_too_large_fails(fake: FakeLodge, tmp_path: Path) -> None:
    _setup(fake, tmp_path, "ok", interval=5)
    original = fake.handle

    def handle(request: httpx.Request) -> httpx.Response:
        if "/outputs/" in request.url.path:
            return httpx.Response(413, json={"detail": {"code": "too_large", "message": "x"}})
        return original(request)

    fake.handle = handle  # type: ignore[method-assign]

    assert run_host(fake, tmp_path / "work") == 0
    assert fake.completes[0]["status"] == "failed"
    assert "as too large" in fake.completes[0]["error_message"]
