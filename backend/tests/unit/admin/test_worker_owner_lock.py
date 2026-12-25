"""A dead supervisor must not make a surviving actor look stopped."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
import uuid

import pytest

from backend.core.ops.worker_owner_lock import stopped_owner_lock


def test_missing_symlink_and_directory_do_not_prove_worker_stopped(tmp_path):
    token = str(uuid.uuid4())
    path = tmp_path / token
    with stopped_owner_lock(str(tmp_path), token) as stopped:
        assert not stopped
    path.symlink_to(tmp_path / "missing")
    with stopped_owner_lock(str(tmp_path), token) as stopped:
        assert not stopped
    path.unlink()
    path.mkdir()
    with stopped_owner_lock(str(tmp_path), token) as stopped:
        assert not stopped


def test_container_supervisor_holds_lock_before_starting_workers(tmp_path, monkeypatch):
    from backend import worker_supervisor
    from backend.config import settings

    monkeypatch.setattr(settings, "worker_recovery_lock_dir", str(tmp_path))
    monkeypatch.setattr(worker_supervisor.os, "getpid", lambda: 1)
    monkeypatch.setattr(worker_supervisor.sys, "platform", "linux")

    def check_owner(_command, *, execution_owner, **_kwargs):
        token, _fd = execution_owner
        with stopped_owner_lock(str(tmp_path), token) as stopped:
            assert not stopped
        return 0

    monkeypatch.setattr(worker_supervisor, "run_supervised", check_owner)
    assert worker_supervisor.main([]) == 0


@pytest.mark.skipif(sys.platform == "win32", reason="requires POSIX process groups and flock")
def test_supervisor_passes_lock_to_worker_process_tree(tmp_path):
    token_path = tmp_path / "token"
    leader_path = tmp_path / "leader"
    worker_path = tmp_path / "worker"
    child = """
import os, sys, time
open(sys.argv[1], 'w').write(str(os.getpid()))
pid = os.fork()
if pid == 0:
    open(sys.argv[2], 'w').write(str(os.getpid()))
    os.write(int(os.environ['LODGE_WORKER_STATUS_FD']), f'{os.getpid()}\\n'.encode())
while True:
    time.sleep(0.05)
"""
    supervisor = """
import sys
from backend.core.ops.worker_owner_lock import create_owner_lock
from backend.worker_supervisor import run_supervised
with create_owner_lock(sys.argv[1]) as owner:
    open(sys.argv[2], 'w').write(owner[0])
    run_supervised([sys.executable, '-c', sys.argv[3], sys.argv[4], sys.argv[5]],
        shutdown_grace_seconds=5, expected_worker_processes=1, execution_owner=owner)
"""
    proc = subprocess.Popen(
        [
            sys.executable,
            "-c",
            supervisor,
            str(tmp_path),
            str(token_path),
            child,
            str(leader_path),
            str(worker_path),
        ],
        start_new_session=True,
    )
    leader = None
    try:
        deadline = time.monotonic() + 15
        while not all(path.exists() for path in (token_path, leader_path, worker_path)):
            assert proc.poll() is None
            assert time.monotonic() < deadline
            time.sleep(0.05)
        token = token_path.read_text()
        leader = int(leader_path.read_text())
        proc.kill()
        proc.wait(timeout=5)
        with stopped_owner_lock(str(tmp_path), token) as stopped:
            assert not stopped
        os.killpg(leader, signal.SIGKILL)
        deadline = time.monotonic() + 5
        while True:
            with stopped_owner_lock(str(tmp_path), token) as stopped:
                if stopped:
                    break
            assert time.monotonic() < deadline
            time.sleep(0.05)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)
        if leader is not None:
            try:
                os.killpg(leader, signal.SIGKILL)
            except ProcessLookupError:
                pass
