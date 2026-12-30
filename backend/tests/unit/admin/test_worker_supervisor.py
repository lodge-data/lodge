from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from backend import worker_supervisor as worker_cli
from backend.config import settings
from backend.worker_supervisor import main, worker_cli_arguments
from backend.workers.ingest import (
    compact_datatable_actor,
    compute_connector_preview,
    process_bulk_upload,
    process_connector_sync,
    process_datatable_upload,
    process_upload,
)


def test_worker_cli_uses_configured_concurrency(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "worker_processes", 3)
    monkeypatch.setattr(settings, "worker_threads", 2)
    monkeypatch.setattr(settings, "worker_queues", "")

    assert worker_cli_arguments() == [
        "dramatiq",
        "backend.workers",
        "--processes",
        "3",
        "--threads",
        "2",
        "--fork-function",
        "backend.worker_metrics:serve_worker_metrics",
    ]


def test_worker_cli_assigns_one_service_to_named_queues(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "worker_processes", 1)
    monkeypatch.setattr(settings, "worker_threads", 2)
    monkeypatch.setattr(
        settings,
        "worker_queues",
        "tabular_materialization, ontology_extraction,entity_resolution,asset_graph",
    )

    assert worker_cli_arguments()[-5:] == [
        "--queues",
        "tabular_materialization",
        "ontology_extraction",
        "entity_resolution",
        "asset_graph",
    ]


def test_worker_cli_refuses_ad_hoc_arguments() -> None:
    with pytest.raises(SystemExit, match="accepts no arguments"):
        main(["--threads", "64"])


def test_worker_cli_runs_dramatiq_in_the_bounded_supervisor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, object] = {}

    def fake_supervisor(
        command: list[str],
        *,
        shutdown_grace_seconds: float,
        expected_worker_processes: int,
    ) -> int:
        captured.update(
            command=command,
            shutdown_grace_seconds=shutdown_grace_seconds,
            expected_worker_processes=expected_worker_processes,
        )
        return 17

    monkeypatch.setattr(settings, "worker_processes", 1)
    monkeypatch.setattr(settings, "worker_threads", 1)
    monkeypatch.setattr(settings, "worker_queues", "tabular_materialization")
    monkeypatch.setattr(settings, "worker_shutdown_grace_seconds", 60)
    monkeypatch.setattr(worker_cli, "run_supervised", fake_supervisor)

    assert main([]) == 17
    assert captured == {
        "command": [
            sys.executable,
            "-m",
            "dramatiq",
            "backend.workers",
            "--processes",
            "1",
            "--threads",
            "1",
            "--fork-function",
            "backend.worker_metrics:serve_worker_metrics",
            "--queues",
            "tabular_materialization",
        ],
        "shutdown_grace_seconds": 60,
        "expected_worker_processes": 1,
    }


def test_process_group_cleanup_does_not_wait_forever_for_unkillable_launcher(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class HungLauncher:
        killed = False

        def poll(self) -> None:
            return None

        def kill(self) -> None:
            self.killed = True

        def wait(self, *, timeout: float) -> None:
            assert timeout == 0.2
            raise subprocess.TimeoutExpired("dramatiq", timeout)

    launcher = HungLauncher()
    monkeypatch.setattr(worker_cli, "_process_group_exists", lambda _group: False)
    monkeypatch.setattr(worker_cli, "_reap_adopted_descendants", lambda: None)

    assert worker_cli._terminate_process_group(launcher, 123, 0.2) is True  # type: ignore[arg-type]
    assert launcher.killed is True


@pytest.mark.parametrize("shutdown_signal", [signal.SIGTERM, signal.SIGHUP])
@pytest.mark.skipif(sys.platform == "win32", reason="process groups require POSIX signals")
def test_supervisor_kills_auxiliary_process_that_survives_worker_shutdown(
    tmp_path: Path,
    shutdown_signal: signal.Signals,
) -> None:
    auxiliary_pid: int | None = None
    auxiliary_pid_path = tmp_path / "auxiliary.pid"
    child = """
import os
import signal
import subprocess
import sys
import time

auxiliary = subprocess.Popen([
    sys.executable,
    '-c',
    'import signal,time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(60)',
])
open(sys.argv[1], 'w').write(str(auxiliary.pid))
signal.signal(signal.SIGTERM, lambda *_args: sys.exit(0))
while True:
    time.sleep(0.1)
"""
    supervisor = subprocess.Popen(
        [
            sys.executable,
            "-c",
            (
                "import sys; from backend.worker_supervisor import run_supervised; "
                "raise SystemExit(run_supervised(sys.argv[1:], shutdown_grace_seconds=0.2, "
                "expected_worker_processes=1))"
            ),
            sys.executable,
            "-c",
            child,
            str(auxiliary_pid_path),
        ],
        cwd=Path(__file__).parents[4],
    )
    try:
        deadline = time.monotonic() + 5
        while not auxiliary_pid_path.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        assert auxiliary_pid_path.exists()
        auxiliary_pid = int(auxiliary_pid_path.read_text())

        supervisor.send_signal(shutdown_signal)
        assert supervisor.wait(timeout=10) == 0

        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            try:
                os.kill(auxiliary_pid, 0)
            except ProcessLookupError:
                break
            time.sleep(0.05)
        else:
            pytest.fail("supervised auxiliary process survived the bounded shutdown")
    finally:
        if supervisor.poll() is None:
            supervisor.kill()
            supervisor.wait(timeout=3)
        if auxiliary_pid is not None:
            try:
                os.kill(auxiliary_pid, signal.SIGKILL)
            except ProcessLookupError:
                pass


@pytest.mark.skipif(sys.platform == "win32", reason="process groups require POSIX signals")
def test_a_stop_reaches_each_worker_process_once(tmp_path: Path) -> None:
    """Dramatiq takes a second signal as an order to drop running jobs."""
    ready, stops = tmp_path / "ready", tmp_path / "stops"
    worker = """
import signal, sys, time
def stop(*_args):
    open(sys.argv[2], 'a').write('stop\\n')
    time.sleep(0.5)
    sys.exit(0)
signal.signal(signal.SIGTERM, stop)
open(sys.argv[1], 'w').write('ready')
time.sleep(60)
"""
    # The launcher passes the signal on and waits, as Dramatiq's does.
    launcher = f"""
import signal, subprocess, sys
worker = subprocess.Popen([sys.executable, '-c', {worker!r}, *sys.argv[1:]])
signal.signal(signal.SIGTERM, lambda *_args: worker.send_signal(signal.SIGTERM))
sys.exit(worker.wait())
"""
    supervisor = subprocess.Popen(
        [
            sys.executable,
            "-c",
            (
                "import sys; from backend.worker_supervisor import run_supervised; "
                "raise SystemExit(run_supervised(sys.argv[1:], shutdown_grace_seconds=5, "
                "expected_worker_processes=1))"
            ),
            sys.executable,
            "-c",
            launcher,
            str(ready),
            str(stops),
        ],
        cwd=Path(__file__).parents[4],
    )
    try:
        deadline = time.monotonic() + 5
        while not ready.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        supervisor.send_signal(signal.SIGTERM)
        assert supervisor.wait(timeout=10) == 0
        assert stops.read_text().splitlines() == ["stop"]
    finally:
        if supervisor.poll() is None:
            supervisor.kill()
            supervisor.wait(timeout=3)


@pytest.mark.skipif(sys.platform == "win32", reason="process groups require POSIX signals")
def test_supervisor_detects_real_worker_exit_while_launcher_and_metrics_survive(
    tmp_path: Path,
) -> None:
    auxiliary_pid: int | None = None
    launcher_pid: int | None = None
    auxiliary_pid_path = tmp_path / "auxiliary.pid"
    launcher_pid_path = tmp_path / "launcher.pid"
    launcher = """
import os
import subprocess
import sys
import time

status_fd = int(os.environ['LODGE_WORKER_STATUS_FD'])
open(sys.argv[2], 'w').write(str(os.getpid()))
auxiliary = subprocess.Popen([
    sys.executable,
    '-c',
    'import signal,time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(60)',
])
open(sys.argv[1], 'w').write(str(auxiliary.pid))
worker = subprocess.Popen([
    sys.executable,
    '-c',
    'import os,time; fd=int(os.environ["LODGE_WORKER_STATUS_FD"]); '
    'os.write(fd, f"{os.getpid()}\\\\n".encode()); os.close(fd); time.sleep(0.1)',
], pass_fds=(status_fd,))
worker.wait()
while True:
    time.sleep(0.1)
"""
    started = time.monotonic()
    supervisor = subprocess.Popen(
        [
            sys.executable,
            "-c",
            (
                "import sys; from backend.worker_supervisor import run_supervised; "
                "raise SystemExit(run_supervised(sys.argv[1:], shutdown_grace_seconds=0.2, "
                "expected_worker_processes=1))"
            ),
            sys.executable,
            "-c",
            launcher,
            str(auxiliary_pid_path),
            str(launcher_pid_path),
        ],
        cwd=Path(__file__).parents[4],
    )
    try:
        assert supervisor.wait(timeout=10) == 1
        assert time.monotonic() - started < 10
        assert auxiliary_pid_path.exists()
        auxiliary_pid = int(auxiliary_pid_path.read_text())
        launcher_pid = int(launcher_pid_path.read_text())
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            try:
                os.kill(auxiliary_pid, 0)
            except ProcessLookupError:
                break
            time.sleep(0.05)
        else:
            pytest.fail("metrics process survived an unexpected WorkerProcess exit")
    finally:
        if supervisor.poll() is None:
            supervisor.kill()
            supervisor.wait(timeout=3)
        if auxiliary_pid is not None:
            try:
                os.kill(auxiliary_pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        if launcher_pid is not None:
            try:
                os.killpg(launcher_pid, signal.SIGKILL)
            except ProcessLookupError:
                pass


@pytest.mark.skipif(sys.platform == "win32", reason="process groups require POSIX signals")
def test_supervisor_fails_closed_when_no_worker_process_reports(tmp_path: Path) -> None:
    launcher_pid: int | None = None
    launcher_pid_path = tmp_path / "launcher.pid"
    launcher = """
import os
import signal
import subprocess
import sys
import time

open(sys.argv[1], 'w').write(str(os.getpid()))
subprocess.Popen([
    sys.executable,
    '-c',
    'import signal,time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(60)',
])
while True:
    time.sleep(0.1)
"""
    supervisor = subprocess.Popen(
        [
            sys.executable,
            "-c",
            (
                "import sys; from backend.worker_supervisor import run_supervised; "
                "raise SystemExit(run_supervised(sys.argv[1:], shutdown_grace_seconds=0.2, "
                "expected_worker_processes=1))"
            ),
            sys.executable,
            "-c",
            launcher,
            str(launcher_pid_path),
        ],
        cwd=Path(__file__).parents[4],
    )
    try:
        assert supervisor.wait(timeout=10) == 1
        launcher_pid = int(launcher_pid_path.read_text())
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            try:
                os.kill(launcher_pid, 0)
            except ProcessLookupError:
                break
            time.sleep(0.05)
        else:
            pytest.fail("launcher without a reported WorkerProcess survived startup deadline")
    finally:
        if supervisor.poll() is None:
            supervisor.kill()
            supervisor.wait(timeout=3)
        if launcher_pid is not None:
            try:
                os.killpg(launcher_pid, signal.SIGKILL)
            except ProcessLookupError:
                pass


def test_worker_queue_names_reject_duplicates(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "worker_queues", "default,default")

    with pytest.raises(ValueError, match="duplicate"):
        _ = settings.worker_queue_names


@pytest.mark.parametrize(
    "actor",
    [
        process_upload,
        process_datatable_upload,
        process_bulk_upload,
        process_connector_sync,
        compute_connector_preview,
        compact_datatable_actor,
    ],
)
def test_ingestion_work_uses_the_shared_autoscaling_queue(actor: object) -> None:
    assert getattr(actor, "queue_name") == "connectors"


def test_the_supervisor_does_not_load_the_worker_actors() -> None:
    """PID 1 of every worker container stays small: it never imports an actor."""

    probe = (
        "import sys, backend.worker_supervisor; "
        "loaded = sorted(m for m in sys.modules if m.startswith('backend.workers')); "
        "print(loaded); sys.exit(1 if loaded else 0)"
    )
    completed = subprocess.run(  # noqa: S603
        [sys.executable, "-c", probe],
        cwd=Path(__file__).resolve().parents[4],
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr


def test_supervised_workers_reserve_one_message_per_queue(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, str] = {}

    class _StopSpawn(Exception):
        pass

    def fake_popen(*_args: object, env: dict[str, str], **_kwargs: object) -> None:
        captured.update(env)
        raise _StopSpawn

    monkeypatch.setattr("backend.worker_supervisor.subprocess.Popen", fake_popen)
    monkeypatch.setenv("dramatiq_queue_prefetch", "8")
    monkeypatch.delenv("dramatiq_delay_queue_prefetch", raising=False)

    with pytest.raises(_StopSpawn):
        worker_cli.run_supervised(
            ["dramatiq"], shutdown_grace_seconds=0.1, expected_worker_processes=1
        )

    assert captured["dramatiq_queue_prefetch"] == "1"
    assert "dramatiq_delay_queue_prefetch" not in captured
