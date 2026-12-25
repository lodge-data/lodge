"""Broker capabilities must never enter a filesystem-unconfined job."""

from __future__ import annotations

import socket
import threading
import uuid
from pathlib import Path

import pytest

from backend.core.sandbox import os_launch, runner_service

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("mode", ["none", "unshare"])
@pytest.mark.parametrize("brokered", [False, True])
@pytest.mark.parametrize("override", [False, True])
def test_runner_refuses_jobs_without_filesystem_isolation(
    monkeypatch, tmp_path: Path, sock_dir: Path, mode: str, brokered: bool, override: bool
) -> None:
    monkeypatch.setattr(os_launch, "resolve_isolation_mode", lambda: mode)
    if override:
        monkeypatch.setenv(os_launch.ALLOW_UNSANDBOXED_ENV, "1")
    else:
        monkeypatch.delenv(os_launch.ALLOW_UNSANDBOXED_ENV, raising=False)
    monkeypatch.setenv(runner_service.JOBS_DIR_ENV, str(sock_dir))
    job_root = sock_dir / "job-1" / "root"
    job_root.mkdir(parents=True)
    marker = job_root / "executed"
    broker_path = sock_dir / "lge-test.sock"
    request = {
        "args": ["/usr/bin/touch", str(marker)],
        "env": {},
        "writable_root": str(job_root),
        "workdir": str(job_root),
        "timeout": 10,
        "cancel_token": uuid.uuid4().hex,
        "extra_binds": [str(broker_path)] if brokered else [],
        "require_bwrap": False,
    }
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as broker:
        broker.bind(str(broker_path))
        with runner_service.SandboxRunnerServer(
            str(sock_dir / "runner.sock"), runner_service.SandboxRunnerHandler
        ) as server:
            thread = threading.Thread(target=server.handle_request)
            thread.start()
            response = os_launch._send_runner_request(sock_dir / "runner.sock", request, timeout=10)
            thread.join(timeout=10)
    assert response["returncode"] == 126
    assert "filesystem and network isolation" in response["stderr"]
    assert not marker.exists()


@pytest.mark.parametrize("mode", ["none", "unshare"])
def test_unsandboxed_override_never_allows_broker_sockets(monkeypatch, tmp_path, mode):
    monkeypatch.setattr(os_launch, "resolve_isolation_mode", lambda: mode)
    monkeypatch.setenv(os_launch.ALLOW_UNSANDBOXED_ENV, "1")
    with pytest.raises(os_launch.SandboxUnavailableError, match="filesystem and network"):
        os_launch.wrap_command(
            ["python", "runner.py"],
            writable_root=tmp_path,
            workdir=tmp_path,
            extra_binds=[tmp_path / "broker.sock"],
        )


def test_network_only_fallback_requires_an_explicit_override(monkeypatch, tmp_path):
    monkeypatch.setattr(os_launch, "resolve_isolation_mode", lambda: "unshare")
    monkeypatch.setattr(os_launch, "_is_linux", lambda: True)
    monkeypatch.setattr(os_launch.shutil, "which", lambda _name: "/usr/bin/unshare")
    monkeypatch.delenv(os_launch.ALLOW_UNSANDBOXED_ENV, raising=False)
    with pytest.raises(os_launch.SandboxUnavailableError, match="filesystem and network"):
        os_launch.wrap_command(["python", "runner.py"], writable_root=tmp_path, workdir=tmp_path)


@pytest.mark.parametrize("secure", [False, True])
def test_filesystem_requirement_preserves_the_requested_network_mode(monkeypatch, tmp_path, secure):
    monkeypatch.setattr(os_launch, "resolve_isolation_mode", lambda: "bwrap")
    monkeypatch.setattr(os_launch.shutil, "which", lambda _name: "/usr/bin/bwrap")
    seen = []

    def build(_bwrap, args, **kwargs):
        seen.append(kwargs["private_network"])
        return args

    monkeypatch.setattr(os_launch, "_bwrap_command", build)
    os_launch.wrap_command(
        ["python", "runner.py"],
        writable_root=tmp_path,
        workdir=tmp_path,
        require_bwrap=secure,
        require_filesystem_isolation=True,
    )
    assert seen == [secure]
