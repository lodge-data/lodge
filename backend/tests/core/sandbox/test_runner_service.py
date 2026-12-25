"""Tests for the dedicated sandbox-runner daemon."""

from __future__ import annotations

import json
import os
import signal
import socket
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path

import pytest

import backend.core.sandbox.runner_service as runner_service
from backend.core.sandbox import os_launch

pytestmark = pytest.mark.unit


def test_runner_stops_a_process_when_its_caller_disconnects(monkeypatch, tmp_path, sock_dir):
    monkeypatch.setattr(os_launch, "wrap_command", lambda args, **_kwargs: args)
    monkeypatch.setenv(runner_service.JOBS_DIR_ENV, str(tmp_path))
    job_root = tmp_path / "job-disconnect" / "root"
    job_root.mkdir(parents=True)
    marker = job_root / "started"
    socket_path = sock_dir / "s.sock"
    request = {
        "args": [
            sys.executable,
            "-c",
            f"import os,time; open({str(marker)!r},'w').write(str(os.getpid())); time.sleep(30)",
        ],
        "env": {},
        "writable_root": str(job_root),
        "workdir": str(job_root),
        "timeout": 30,
        "cancel_token": uuid.uuid4().hex,
    }
    pid = None
    with runner_service.SandboxRunnerServer(
        str(socket_path), runner_service.SandboxRunnerHandler
    ) as server:
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
                client.connect(str(socket_path))
                body = json.dumps(request).encode()
                client.sendall(len(body).to_bytes(8, "big") + body)
                deadline = time.monotonic() + 5
                while not marker.exists() and time.monotonic() < deadline:
                    time.sleep(0.01)
                assert marker.exists(), "sandbox process never started"
                pid = int(marker.read_text())
            assert runner_service.ACTIVE_JOBS.wait_until_idle(5) == 0
            with pytest.raises(ProcessLookupError):
                os.kill(pid, 0)
            pid = None
        finally:
            if pid is not None:
                try:
                    os.kill(pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
            server.shutdown()
            thread.join(timeout=5)


def test_secure_execution_rejects_a_runner_without_filesystem_isolation(
    monkeypatch, tmp_path: Path, sock_dir: Path
) -> None:
    monkeypatch.setattr(os_launch, "resolve_isolation_mode", lambda: "none")
    monkeypatch.setenv(runner_service.JOBS_DIR_ENV, str(tmp_path))
    job_root = tmp_path / "job-unisolated" / "root"
    job_root.mkdir(parents=True)
    marker = job_root / "executed"
    socket_path = sock_dir / "s.sock"
    request = {
        "secure_execution": {
            "args": ["/usr/bin/touch", str(marker)],
            "env": {},
            "writable_root": str(job_root),
            "workdir": str(job_root),
            "timeout": 10,
            "cancel_token": uuid.uuid4().hex,
            "require_bwrap": True,
        }
    }
    with runner_service.SandboxRunnerServer(
        str(socket_path), runner_service.SandboxRunnerHandler
    ) as server:
        thread = threading.Thread(target=server.handle_request)
        thread.start()
        response = os_launch._send_runner_request(socket_path, request, timeout=10)
        thread.join(timeout=10)
    assert response["returncode"] == 126
    assert "filesystem and network isolation" in response["stderr"]
    assert not marker.exists()


def test_socket_mode_defaults_to_appuser_group_access(monkeypatch) -> None:
    monkeypatch.delenv(runner_service.SOCKET_MODE_ENV, raising=False)

    assert runner_service._socket_mode_from_env() == 0o660


def test_socket_gid_defaults_to_appuser_group(monkeypatch) -> None:
    monkeypatch.delenv(runner_service.SOCKET_GID_ENV, raising=False)

    assert runner_service._socket_gid_from_env() == 1000


@pytest.mark.parametrize("value", ["0600", "0660", "0777"])
def test_socket_mode_accepts_safe_octal_modes(monkeypatch, value: str) -> None:
    monkeypatch.setenv(runner_service.SOCKET_MODE_ENV, value)

    assert runner_service._socket_mode_from_env() == int(value, 8)


@pytest.mark.parametrize("value", ["abc", "0778", "1777", "0555"])
def test_socket_mode_rejects_invalid_modes(monkeypatch, value: str) -> None:
    monkeypatch.setenv(runner_service.SOCKET_MODE_ENV, value)

    with pytest.raises(ValueError):
        runner_service._socket_mode_from_env()


@pytest.mark.parametrize("value", ["", "0", "1000", "65534"])
def test_socket_gid_accepts_empty_or_numeric_values(monkeypatch, value: str) -> None:
    monkeypatch.setenv(runner_service.SOCKET_GID_ENV, value)

    expected = None if value == "" else int(value)
    assert runner_service._socket_gid_from_env() == expected


@pytest.mark.parametrize("value", ["appuser", "-1"])
def test_socket_gid_rejects_invalid_values(monkeypatch, value: str) -> None:
    monkeypatch.setenv(runner_service.SOCKET_GID_ENV, value)

    with pytest.raises(ValueError):
        runner_service._socket_gid_from_env()


def test_prepare_jobs_dir_makes_volume_writable_for_appuser(monkeypatch, tmp_path) -> None:
    jobs_dir = tmp_path / "sandbox-jobs"
    monkeypatch.setenv(runner_service.JOBS_DIR_ENV, str(jobs_dir))
    monkeypatch.setenv(runner_service.JOBS_UID_ENV, str(runner_service.os.getuid()))
    monkeypatch.setenv(runner_service.JOBS_GID_ENV, str(runner_service.os.getgid()))
    monkeypatch.setenv(runner_service.JOBS_MODE_ENV, "0770")

    runner_service._prepare_jobs_dir()

    stat_result = jobs_dir.stat()
    assert stat_result.st_uid == runner_service.os.getuid()
    assert stat_result.st_gid == runner_service.os.getgid()
    assert stat_result.st_mode & 0o777 == 0o770


@pytest.mark.parametrize("value", ["abc", "1777", "0777", "0750", "0700"])
def test_jobs_mode_rejects_invalid_or_non_group_writable_modes(
    monkeypatch,
    value: str,
) -> None:
    monkeypatch.setenv(runner_service.JOBS_MODE_ENV, value)

    with pytest.raises(ValueError):
        runner_service._jobs_mode_from_env()


def test_grant_jobs_group_access_grants_group_access(
    monkeypatch,
    tmp_path,
) -> None:
    """A finished job's files become group-readable so the non-root submitter
    can copy them back (the PermissionError on root-only error.json)."""
    monkeypatch.setenv(runner_service.JOBS_GID_ENV, str(runner_service.os.getgid()))
    root = tmp_path / "root"
    nested = root / "outputs"
    nested.mkdir(parents=True)
    # Simulate root-written output files with no group access.
    error_json = root / "error.json"
    error_json.write_text("{}", encoding="utf-8")
    manifest = nested / "manifest.json"
    manifest.write_text("{}", encoding="utf-8")
    for path in (error_json, manifest):
        runner_service.os.chmod(path, 0o600)
    runner_service.os.chmod(nested, 0o700)

    runner_service._grant_jobs_group_access(root)

    # Files gained group read+write; directories gained group rwx (search).
    assert error_json.stat().st_mode & 0o060 == 0o060
    assert manifest.stat().st_mode & 0o060 == 0o060
    assert nested.stat().st_mode & 0o070 == 0o070
    assert error_json.stat().st_gid == runner_service.os.getgid()


def test_grant_jobs_group_access_skips_symlinks(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv(runner_service.JOBS_GID_ENV, str(runner_service.os.getgid()))
    root = tmp_path / "root"
    root.mkdir()
    target = root / "real.json"
    target.write_text("{}", encoding="utf-8")
    link = root / "link.json"
    link.symlink_to(target)

    # Must not raise or follow the symlink to chmod the target through it.
    runner_service._grant_jobs_group_access(root)
    assert link.is_symlink()


def test_prepare_jobs_dir_rejects_relative_paths(monkeypatch) -> None:
    monkeypatch.setenv(runner_service.JOBS_DIR_ENV, "sandbox-jobs")

    with pytest.raises(ValueError):
        runner_service._prepare_jobs_dir()


def test_extra_binds_accept_only_egress_socket_at_jobs_root(
    monkeypatch,
    tmp_path,
) -> None:
    jobs_dir = Path(tempfile.mkdtemp(prefix="lr"))
    path = jobs_dir / "lge-test.sock"
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(str(path))
    monkeypatch.setenv(runner_service.JOBS_DIR_ENV, str(jobs_dir))
    try:
        assert runner_service._validated_extra_binds([str(path)]) == [path]
    finally:
        server.close()
        path.unlink(missing_ok=True)
        jobs_dir.rmdir()


def test_tmp_dir_accepts_only_existing_directory_inside_writable_root(tmp_path: Path) -> None:
    writable_root = tmp_path / "job"
    tmp_dir = writable_root / "work" / ".tmp"
    tmp_dir.mkdir(parents=True)

    assert runner_service._validated_tmp_dir(str(tmp_dir), writable_root=writable_root) == tmp_dir
    assert runner_service._validated_tmp_dir(None, writable_root=writable_root) is None


@pytest.mark.parametrize("raw_tmp_dir", [42, "missing"])
def test_tmp_dir_rejects_invalid_paths(tmp_path: Path, raw_tmp_dir: object) -> None:
    writable_root = tmp_path / "job"
    writable_root.mkdir()

    with pytest.raises(ValueError, match="tmp_dir"):
        runner_service._validated_tmp_dir(raw_tmp_dir, writable_root=writable_root)


def test_tmp_dir_rejects_existing_directory_outside_writable_root(tmp_path: Path) -> None:
    writable_root = tmp_path / "job"
    writable_root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()

    with pytest.raises(ValueError, match="inside writable_root"):
        runner_service._validated_tmp_dir(str(outside), writable_root=writable_root)


@pytest.mark.parametrize("name", ["other.sock", "lge-not-a-socket.sock"])
def test_extra_binds_reject_non_broker_paths(
    monkeypatch,
    tmp_path,
    name: str,
) -> None:
    jobs_dir = tmp_path / "sandbox-jobs"
    jobs_dir.mkdir()
    path = jobs_dir / name
    path.write_text("not a socket", encoding="utf-8")
    monkeypatch.setenv(runner_service.JOBS_DIR_ENV, str(jobs_dir))

    with pytest.raises(ValueError):
        runner_service._validated_extra_binds([str(path)])


# ---------------------------------------------------------------------------
# Graceful drain (rolling deploys) and the client-side connect retry.


class TestActiveJobTracker:
    def test_counts_enter_and_exit(self) -> None:
        tracker = runner_service.ActiveJobTracker()
        assert tracker.count == 0
        with tracker:
            assert tracker.count == 1
            with tracker:
                assert tracker.count == 2
        assert tracker.count == 0

    def test_wait_until_idle_returns_zero_once_jobs_finish(self) -> None:
        tracker = runner_service.ActiveJobTracker()
        release = threading.Event()

        def _job() -> None:
            with tracker:
                release.wait(timeout=5)

        thread = threading.Thread(target=_job)
        thread.start()
        deadline = time.monotonic() + 5
        while tracker.count == 0 and time.monotonic() < deadline:
            time.sleep(0.01)
        assert tracker.count == 1

        release.set()
        assert tracker.wait_until_idle(5.0) == 0
        thread.join(timeout=5)

    def test_wait_until_idle_times_out_with_remaining_count(self) -> None:
        tracker = runner_service.ActiveJobTracker()
        tracker.__enter__()
        try:
            assert tracker.wait_until_idle(0.05) == 1
        finally:
            tracker.__exit__(None, None, None)


class TestShutdownSignalHandlers:
    def test_sigterm_stops_the_accept_loop_without_killing_the_process(
        self, sock_dir: Path
    ) -> None:
        socket_path = sock_dir / "s.sock"
        previous_term = signal.getsignal(signal.SIGTERM)
        previous_int = signal.getsignal(signal.SIGINT)
        try:
            with runner_service.SandboxRunnerServer(
                str(socket_path), runner_service.SandboxRunnerHandler
            ) as server:
                runner_service._install_shutdown_signal_handlers(server)
                serve_thread = threading.Thread(target=server.serve_forever)
                serve_thread.start()

                handler = signal.getsignal(signal.SIGTERM)
                assert callable(handler)
                handler(signal.SIGTERM, None)

                serve_thread.join(timeout=5)
                assert not serve_thread.is_alive(), "serve_forever must exit on SIGTERM"
        finally:
            signal.signal(signal.SIGTERM, previous_term)
            signal.signal(signal.SIGINT, previous_int)


class TestRunnerConnectRetry:
    def test_connect_retries_until_the_socket_appears(
        self, sock_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        socket_path = sock_dir / "s.sock"
        monkeypatch.setattr(os_launch, "_RUNNER_CONNECT_RETRY_WINDOW_SECONDS", 5.0)
        monkeypatch.setattr(os_launch, "_RUNNER_CONNECT_RETRY_DELAY_SECONDS", 0.05)

        listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)

        def _bind_late() -> None:
            time.sleep(0.3)
            listener.bind(str(socket_path))
            listener.listen(1)

        binder = threading.Thread(target=_bind_late)
        binder.start()
        try:
            client = os_launch._connect_runner_socket(socket_path, timeout=5)
            client.close()
        finally:
            binder.join(timeout=5)
            listener.close()

    def test_connect_gives_up_after_the_retry_window(
        self, sock_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        socket_path = sock_dir / "s.sock"  # nothing ever binds it
        monkeypatch.setattr(os_launch, "_RUNNER_CONNECT_RETRY_WINDOW_SECONDS", 0.2)
        monkeypatch.setattr(os_launch, "_RUNNER_CONNECT_RETRY_DELAY_SECONDS", 0.05)

        with pytest.raises(FileNotFoundError):
            os_launch._connect_runner_socket(socket_path, timeout=1)

    def test_stale_socket_file_is_retried_then_raises(
        self, sock_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # A socket file with no listener (crashed runner) refuses connections.
        socket_path = sock_dir / "s.sock"
        stale = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        stale.bind(str(socket_path))
        stale.close()  # closed without listening: connect now refuses

        monkeypatch.setattr(os_launch, "_RUNNER_CONNECT_RETRY_WINDOW_SECONDS", 0.2)
        monkeypatch.setattr(os_launch, "_RUNNER_CONNECT_RETRY_DELAY_SECONDS", 0.05)

        with pytest.raises(ConnectionRefusedError):
            os_launch._connect_runner_socket(socket_path, timeout=1)


def test_secure_job_tree_gains_group_access_before_the_job_runs(monkeypatch, tmp_path) -> None:
    """A capability-dropped jail enters the submitter's 0700 tree only through
    the jobs group, so the grant must land before the command starts."""
    monkeypatch.setenv(runner_service.JOBS_DIR_ENV, str(tmp_path))
    monkeypatch.setenv(runner_service.JOBS_GID_ENV, str(os.getgid()))
    root = tmp_path / "root"
    inputs = root / "inputs"
    inputs.mkdir(parents=True)
    context = root / "context.json"
    context.write_text("{}", encoding="utf-8")
    os.chmod(context, 0o600)
    os.chmod(inputs, 0o700)
    os.chmod(root, 0o700)
    modes_at_launch: dict[str, int] = {}

    def fake_run(command, **_kwargs):
        for path in (root, inputs, context):
            modes_at_launch[path.name] = path.stat().st_mode & 0o777
        return runner_service.subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(os_launch, "wrap_command", lambda args, **_kwargs: args)
    monkeypatch.setattr(runner_service, "run_cancellable_subprocess", fake_run)

    response = runner_service._run_request(
        {
            "args": ["/bin/true"],
            "env": {},
            "writable_root": str(root),
            "workdir": str(root),
            "timeout": 10,
            "cancel_token": uuid.uuid4().hex,
            "require_bwrap": True,
        }
    )

    assert response["returncode"] == 0
    assert modes_at_launch == {"root": 0o770, "inputs": 0o770, "context.json": 0o660}


@pytest.mark.parametrize(
    ("euid", "gid", "expected"),
    [(0, "1000", [[0, 1000]]), (1000, "1000", []), (0, "", [])],
)
def test_runner_joins_the_jobs_group_only_as_root_with_a_jobs_gid(
    monkeypatch, euid: int, gid: str, expected: list[list[int]]
) -> None:
    monkeypatch.setenv(runner_service.JOBS_GID_ENV, gid)
    monkeypatch.setattr(runner_service.os, "geteuid", lambda: euid)
    monkeypatch.setattr(runner_service.os, "getgroups", lambda: [0])
    joined: list[list[int]] = []
    monkeypatch.setattr(runner_service.os, "setgroups", joined.append)

    runner_service._join_jobs_group()

    assert joined == expected


def test_group_grant_leaves_paths_that_already_have_access(monkeypatch, tmp_path) -> None:
    """The post-job pass over an unchanged tree only reads metadata."""
    monkeypatch.setenv(runner_service.JOBS_GID_ENV, str(os.getgid()))
    root = tmp_path / "root"
    (root / "site-packages").mkdir(parents=True)
    (root / "site-packages" / "mod.py").write_text("", encoding="utf-8")
    runner_service._grant_jobs_group_access(root)
    changed: list[int] = []
    monkeypatch.setattr(runner_service.os, "fchmod", lambda fd, mode: changed.append(fd))
    monkeypatch.setattr(runner_service.os, "fchown", lambda fd, uid, gid: changed.append(fd))

    runner_service._grant_jobs_group_access(root)

    assert changed == []
