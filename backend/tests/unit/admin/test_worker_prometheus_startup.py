"""The exporter must start even if workers import slowly."""

from __future__ import annotations

import os
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from backend.worker_metrics import ExplicitWorkerPrometheus
from backend.worker_supervisor import worker_cli_arguments

pytestmark = pytest.mark.unit


def test_explicit_prometheus_does_not_register_a_second_exporter() -> None:
    assert ExplicitWorkerPrometheus().forks == []


def test_worker_exporter_starts_when_actor_loading_exceeds_fork_wait(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.config import settings

    monkeypatch.setattr(settings, "worker_processes", 1)
    monkeypatch.setattr(settings, "worker_threads", 1)
    monkeypatch.setattr(settings, "worker_queues", "")
    marker = tmp_path / "worker-imported"
    (tmp_path / "slow_test_broker.py").write_text(
        "import time\n"
        "from pathlib import Path\n"
        "from dramatiq.brokers.stub import StubBroker\n"
        "from backend.worker_metrics import ExplicitWorkerPrometheus\n"
        "time.sleep(5)\n"
        f"Path({str(marker)!r}).write_text('ready')\n"
        "broker = StubBroker(middleware=[ExplicitWorkerPrometheus()])\n"
    )
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    arguments = worker_cli_arguments()
    arguments[1] = "slow_test_broker:broker"
    arguments.extend(("--worker-fork-timeout", "100"))
    env = os.environ.copy()
    env.update(
        PYTHONPATH=os.pathsep.join((str(tmp_path), str(Path(__file__).resolve().parents[4]))),
        LODGE_DRAMATIQ_PROMETHEUS_PORT=str(port),
        LODGE_LOCAL_WORKTREE_KEY="",
        dramatiq_prom_db=str(tmp_path / "metrics"),
    )
    with (tmp_path / "worker.log").open("wb") as output:
        proc = subprocess.Popen(
            [sys.executable, "-m", *arguments],
            env=env,
            stdout=output,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        try:
            deadline = time.monotonic() + 4
            while True:
                assert proc.poll() is None, (tmp_path / "worker.log").read_text()
                try:
                    with urllib.request.urlopen(
                        f"http://127.0.0.1:{port}/metrics", timeout=0.3
                    ) as response:
                        assert response.status == 200
                    break
                except (OSError, urllib.error.URLError):
                    if time.monotonic() >= deadline:
                        pytest.fail((tmp_path / "worker.log").read_text())
                    time.sleep(0.05)
            assert not marker.exists(), "exporter started only after slow actor import"
            deadline = time.monotonic() + 8
            while not marker.exists() and time.monotonic() < deadline:
                assert proc.poll() is None, (tmp_path / "worker.log").read_text()
                time.sleep(0.05)
            assert marker.exists(), (tmp_path / "worker.log").read_text()
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/metrics", timeout=1) as response:
                assert response.status == 200
        finally:
            os.killpg(proc.pid, signal.SIGTERM)
            try:
                proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait(timeout=5)


@pytest.mark.parametrize("explicit", [False, True])
def test_real_worker_registers_exactly_one_exporter_for_each_entrypoint(explicit: bool) -> None:
    code = (
        "import sys\n"
        "from backend.config import settings\n"
        f"explicit = {explicit!r}\n"
        "sys.argv = ['dramatiq', 'backend.workers', '--processes', "
        "str(settings.worker_processes), '--threads', str(settings.worker_threads)]\n"
        "if explicit: sys.argv.extend(['--fork-function', "
        "'backend.worker_metrics:serve_worker_metrics'])\n"
        "from backend.workers import broker\n"
        "from dramatiq.middleware.prometheus import Prometheus\n"
        "middleware = [m for m in broker.middleware if isinstance(m, Prometheus)]\n"
        "assert len(middleware) == 1\n"
        "assert len(middleware[0].forks) == (0 if explicit else 1)\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, timeout=45, check=False
    )
    assert result.returncode == 0, result.stderr
