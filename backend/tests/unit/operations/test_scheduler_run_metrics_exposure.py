"""The run-lifecycle metrics must be scrapable and alerted on.

The recovery sweep runs inside the scheduler process, so
``lodge_runs_by_phase`` and ``lodge_run_recovery_dispatches_total`` only exist
there. From 2026-09-26 to 2026-10-05 every materialization Container App Job
execution failed at startup and nothing alerted, because Prometheus had no
target for the scheduler and no rule watched these series.
"""

from __future__ import annotations

import socket
import urllib.request
from pathlib import Path

import pytest
import yaml

import backend.workers.scheduler as scheduler
from backend.core.runtime.contract import RunPhase
from backend.core.runtime.metrics import record_phase_counts, record_recovery_dispatches

pytestmark = pytest.mark.unit

ROOT = Path(__file__).parents[4]
MONITORING = ROOT / "infra" / "monitoring"
needs_monitoring = pytest.mark.skipif(
    not MONITORING.exists(), reason="hosted monitoring config is not in the public tree"
)


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _load(path: Path) -> dict:
    return yaml.safe_load(path.read_text())


def _alerts() -> dict[str, dict]:
    rules = _load(MONITORING / "alerts.yml")["groups"][0]["rules"]
    return {rule["alert"]: rule for rule in rules}


def test_scheduler_serves_run_lifecycle_metrics(monkeypatch: pytest.MonkeyPatch) -> None:
    port = _free_port()
    monkeypatch.setenv(scheduler.METRICS_PORT_ENV, str(port))
    record_phase_counts("exposure_probe", {"queued": 4, "running": 1, "stalled": 0})
    record_recovery_dispatches("exposure_probe", 2)

    assert scheduler.start_metrics_server() == port

    body = urllib.request.urlopen(f"http://127.0.0.1:{port}/metrics", timeout=5).read().decode()
    assert 'lodge_runs_by_phase{kind="exposure_probe",phase="queued"} 4.0' in body
    assert 'lodge_run_recovery_dispatches_total{kind="exposure_probe"} 2.0' in body


def test_metrics_server_is_off_without_a_port(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(scheduler.METRICS_PORT_ENV, raising=False)
    assert scheduler.start_metrics_server() is None


@pytest.mark.parametrize("raw", ["not-a-port", "99999"])
def test_bad_port_never_stops_the_scheduler(monkeypatch: pytest.MonkeyPatch, raw: str) -> None:
    monkeypatch.setenv(scheduler.METRICS_PORT_ENV, raw)
    assert scheduler.start_metrics_server() is None


def test_bind_failure_never_stops_the_scheduler(monkeypatch: pytest.MonkeyPatch) -> None:
    with socket.socket() as busy:
        busy.bind(("0.0.0.0", 0))
        busy.listen()
        monkeypatch.setenv(scheduler.METRICS_PORT_ENV, str(busy.getsockname()[1]))
        assert scheduler.start_metrics_server() is None


@needs_monitoring
def test_prometheus_scrapes_the_port_compose_gives_the_scheduler() -> None:
    compose = _load(ROOT / "docker-compose.yml")
    env = compose["services"]["scheduler"]["environment"]
    port = next(
        item.split("=", 1)[1] for item in env if item.startswith(f"{scheduler.METRICS_PORT_ENV}=")
    )

    jobs = {job["job_name"]: job for job in _load(MONITORING / "prometheus.yml")["scrape_configs"]}
    targets = jobs["lodge-scheduler"]["static_configs"][0]["targets"]
    assert targets == [f"scheduler:{port}"]


@needs_monitoring
def test_run_alerts_cover_unclaimed_dispatch_and_queued_backlog() -> None:
    alerts = _alerts()
    phases = {phase.value for phase in RunPhase}
    assert "queued" in phases

    unclaimed = alerts["LodgeRunsUnclaimedRedispatched"]
    assert "lodge_run_recovery_dispatches_total" in unclaimed["expr"]
    assert unclaimed["labels"]["severity"] == "critical"

    backlog = alerts["LodgeRunsQueuedBacklog"]
    assert 'lodge_runs_by_phase{phase="queued"}' in backlog["expr"]

    down = alerts["LodgeSchedulerExporterDown"]
    assert down["expr"] == 'up{job="lodge-scheduler"} == 0'

    for name in (unclaimed, backlog, down):
        assert name["for"]
        summary = name["annotations"]["summary"]
        assert summary.startswith(("Queued", "More than", "Scheduler"))
    for name in (unclaimed, backlog):
        assert "Container App Job" in name["annotations"]["summary"]
        assert "worker queues" in name["annotations"]["summary"]


@needs_monitoring
def test_a_stale_dispatch_loop_pages() -> None:
    stalled = _alerts()["LodgeRunDispatchStalled"]
    assert "lodge_run_dispatch_last_success_timestamp_seconds" in stalled["expr"]
    assert stalled["labels"]["severity"] == "critical"
    assert stalled["for"]
