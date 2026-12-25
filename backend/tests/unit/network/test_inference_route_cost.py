"""Unit tests for compute-time inference cost metering (no queue-wait overbilling)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from backend.modules.modeling.inference import _billed_compute_ms, _route_cost
from backend.modules.modeling.serving_cost import accrued_request_cost


def _t4_profile():
    return SimpleNamespace(
        cpu_millicores=8000,
        memory_mib=57344,
        accelerator_count=1,
        cpu_rate_microusd_per_second=22,
        memory_gib_rate_microusd_per_second=3,
        gpu_rate_microusd_per_second=639,
    )


def test_warm_queued_request_bills_container_inference_time_not_queue_wait() -> None:
    profile = _t4_profile()
    started = datetime(2026, 12, 12, 12, 0, 0, tzinfo=timezone.utc)
    completed = started + timedelta(seconds=160)
    request = SimpleNamespace(routing_state={"azure_started_at": started.isoformat()})

    # 140s queued behind sibling requests + 20s actual GPU compute.
    telemetry = {"cold_start": False, "model_load_ms": 15_000.0, "inference_ms": 20_000.0}
    cost = _route_cost(request, profile, completed, 160_000, telemetry=telemetry)

    assert cost == accrued_request_cost(profile, 20_000)
    assert cost < accrued_request_cost(profile, 160_000) // 4


def test_cold_start_request_includes_model_load_time_bounded_by_wall_clock() -> None:
    profile = _t4_profile()
    started = datetime(2026, 12, 12, 12, 0, 0, tzinfo=timezone.utc)
    completed = started + timedelta(seconds=45)
    request = SimpleNamespace(routing_state={"azure_started_at": started.isoformat()})

    telemetry = {"cold_start": True, "model_load_ms": 12_000.0, "inference_ms": 5_000.0}
    cost = _route_cost(request, profile, completed, 45_000, telemetry=telemetry)

    assert cost == accrued_request_cost(profile, 17_000)
    # Reported compute time above wall-clock is clamped to wall-clock.
    over = {"cold_start": True, "model_load_ms": 9_000, "inference_ms": 5_000}
    assert _billed_compute_ms(10_000, over) == 10_000


def test_missing_or_invalid_telemetry_falls_back_to_wall_clock_and_runner_is_free() -> None:
    profile = _t4_profile()
    started = datetime(2026, 12, 12, 12, 0, 0, tzinfo=timezone.utc)
    completed = started + timedelta(seconds=30)

    # Runner route without azure_started_at bills 0.
    runner_req = SimpleNamespace(routing_state={"route": "runner", "phase": "succeeded"})
    assert (
        _route_cost(runner_req, profile, completed, 30_000, telemetry={"inference_ms": 5_000}) == 0
    )

    # Failure / missing telemetry bills Azure wall-clock time.
    azure_req = SimpleNamespace(routing_state={"azure_started_at": started.isoformat()})
    expected = accrued_request_cost(profile, 30_000)
    assert _route_cost(azure_req, profile, completed, 30_000, telemetry=None) == expected
    assert _billed_compute_ms(12_000, {"inference_ms": float("nan")}) == 12_000
    assert _billed_compute_ms(12_000, {"inference_ms": 0}) == 12_000
    assert _billed_compute_ms(12_000, {"inference_ms": True}) == 12_000
