"""Main compaction paces itself from injected database pressure, under its ceiling."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import ValidationError

from backend.config.workers import WorkerSettings
from backend.modules.project_branches.compaction_governor import IopsGovernor
from backend.modules.project_branches.compaction_pacing import (
    CEILING,
    MIN_BATCH_ROWS,
    MIN_FACTOR,
    NO_READING,
    CompactionPacer,
    PacingPolicy,
    PressureReading,
    PressureSampler,
    in_quiet_hours,
    parse_quiet_hours,
)
from backend.tests.support.fake_clock import FakeClock

pytestmark = pytest.mark.unit

IDLE = PressureReading(io_waiting=0, active=1, blks_read_per_second=50.0, probe_ms=2.0)
BUSY = PressureReading(io_waiting=1, active=2, blks_read_per_second=200.0, probe_ms=3.0)
HEAVY = PressureReading(io_waiting=5, active=9, blks_read_per_second=9_000.0, probe_ms=40.0)


def _policy(**overrides: Any) -> PacingPolicy:
    """The default settings' policy, with quiet hours 05-12 UTC."""

    policy = PacingPolicy.from_settings(WorkerSettings(main_compaction_quiet_hours="05-12"))
    return replace(policy, **overrides)


def _pacer(
    readings: Iterator[PressureReading | None] | list[PressureReading | None],
    clock: FakeClock,
    *,
    hour: int = 15,
    **policy: Any,
) -> CompactionPacer:
    source = iter(readings)
    return CompactionPacer(
        _policy(**policy),
        lambda: next(source),
        clock=clock,
        sleep=clock.sleep,
        utc_now=lambda: datetime(2026, 9, 26, hour, tzinfo=UTC),
    )


def _batch(pacer: CompactionPacer, clock: FakeClock, ios: float, seconds: float = 3.0) -> None:
    clock.now += seconds  # the batch's own work; past the sample interval
    pacer.after_batch(ios, lambda: None)


def test_quiet_hours_parse_and_wrap_midnight() -> None:
    assert parse_quiet_hours("") is None
    assert parse_quiet_hours(" 05-12 ") == (5, 12)
    assert [h for h in range(24) if in_quiet_hours(h, (5, 12))] == list(range(5, 12))
    assert [h for h in range(24) if in_quiet_hours(h, (22, 6))] == [0, 1, 2, 3, 4, 5, 22, 23]
    assert not in_quiet_hours(3, None)
    for bad in ("5-12", "05:12", "24-02", "07-07", "05-25"):
        with pytest.raises(ValueError):
            parse_quiet_hours(bad)


def test_settings_default_conservatively_and_reject_bad_quiet_hours() -> None:
    settings = WorkerSettings()
    assert settings.main_compaction_iops_share == 0.1
    assert settings.main_compaction_quiet_hours == ""
    assert WorkerSettings(main_compaction_quiet_hours="05-12").main_compaction_quiet_hours
    with pytest.raises(ValidationError):
        WorkerSettings(main_compaction_quiet_hours="5am-noon")


def test_the_ceiling_is_higher_inside_the_quiet_window() -> None:
    clock = FakeClock()
    day = _pacer([], clock, hour=15)
    quiet = _pacer([], clock, hour=6)
    assert day.window == "day" and day.ceiling_iops() == pytest.approx(230.0)
    assert quiet.window == "quiet" and quiet.ceiling_iops() == pytest.approx(1_150.0)
    none = _pacer([], clock, hour=6, quiet_hours=None)
    assert none.window == "day"


def test_idle_readings_ramp_to_the_ceiling_and_full_batches() -> None:
    clock = FakeClock()
    pacer = _pacer([IDLE] * 20, clock)
    assert pacer.batch_rows() < 5_000  # it starts cautiously
    for _ in range(10):
        _batch(pacer, clock, 10.0)
        assert pacer.governor.budget_iops <= pacer.ceiling_iops() + 1e-9
    assert pacer.factor == 1.0
    assert pacer.batch_rows() == 5_000
    assert pacer.governor.budget_iops == pytest.approx(230.0)
    assert pacer.reason is None


def test_pressure_halves_the_rate_and_the_batch_and_names_the_reason() -> None:
    clock = FakeClock()
    pacer = _pacer([IDLE] * 5 + [BUSY, BUSY], clock)
    for _ in range(5):
        _batch(pacer, clock, 10.0)
    assert pacer.factor == 1.0
    _batch(pacer, clock, 10.0)
    assert pacer.factor == 0.5 and pacer.batch_rows() == 2_500
    assert pacer.reason == "io_waiting"
    # The slower budget makes the next batch wait, charged to the pressure.
    _batch(pacer, clock, 2_300.0, seconds=3.0)
    assert pacer.factor == 0.25
    assert pacer.throttled["io_waiting"] > 0
    assert CEILING not in pacer.throttled


@pytest.mark.parametrize(
    "reading, reason",
    [
        (PressureReading(0, 12, None, 1.0), "active"),
        (PressureReading(0, 0, 4_500.0, 1.0), "blks_read"),
        (PressureReading(0, 0, 10.0, 800.0), "probe_latency"),
    ],
)
def test_every_signal_can_pause(reading: PressureReading, reason: str) -> None:
    clock = FakeClock()
    pacer = _pacer([reading, IDLE], clock)
    _batch(pacer, clock, 0.0)
    assert pacer.pauses == 1 and pacer.throttled[reason] == pytest.approx(5.0)


def test_heavy_pressure_pauses_with_growing_backoff_until_it_clears() -> None:
    clock = FakeClock()
    checkpoints = []
    pacer = _pacer([HEAVY, HEAVY, HEAVY, IDLE, HEAVY, IDLE], clock)
    clock.now += 3.0
    pacer.after_batch(0.0, lambda: checkpoints.append(clock.now))
    # 5 s, then 10 s, then 20 s, re-reading after each, sleeping in <= 5 s slices.
    assert pacer.pauses == 3
    assert pacer.throttled["io_waiting"] == pytest.approx(35.0)
    assert max(clock.sleeps) <= 5.0
    assert len(checkpoints) == 7  # a cancel or lost lease is seen within every slice
    assert pacer.factor == MIN_FACTOR * 1.5  # the clearing reading starts the ramp
    # Batches stay at the floor: pressure lengthens the waits, not the commit count.
    assert pacer.batch_rows() == MIN_BATCH_ROWS
    # Pressure that returns after a clear reading starts the backoff over.
    _batch(pacer, clock, 0.0)
    assert pacer.pauses == 4
    assert pacer.throttled["io_waiting"] == pytest.approx(40.0)


def test_pressure_is_read_at_most_once_per_sample_interval() -> None:
    clock = FakeClock()
    calls = []

    def read() -> PressureReading:
        calls.append(clock.now)
        return IDLE

    pacer = CompactionPacer(_policy(), read, clock=clock, sleep=clock.sleep)
    for _ in range(20):
        clock.now += 0.25
        pacer.after_batch(0.0, lambda: None)
    assert len(calls) == 3  # 5 s of batches at a 2 s interval
    assert all(b - a >= 2.0 for a, b in zip(calls, calls[1:]))


def test_no_reading_holds_the_rate() -> None:
    clock = FakeClock()
    pacer = _pacer([None, None, None], clock)
    before = pacer.factor
    for _ in range(3):
        _batch(pacer, clock, 100.0)
    assert pacer.factor == before
    assert pacer.reason == NO_READING
    assert pacer.last is None


def test_spend_never_outruns_the_ceiling_whatever_the_readings() -> None:
    clock = FakeClock()
    pattern = [IDLE, IDLE, BUSY, IDLE, None, HEAVY, IDLE, IDLE, IDLE, BUSY]
    pacer = _pacer((pattern[i % len(pattern)] for i in range(10_000)), clock, hour=6)
    start = clock.now
    for batch in range(300):
        _batch(pacer, clock, 5_000 * 10.2 if batch % 5 == 0 else 700.0, seconds=0.2)
    elapsed = clock.now - start
    ceiling = pacer.ceiling_iops()
    # One second of burst credit at most, as the governor allows.
    assert pacer.governor.spent <= ceiling * (elapsed + 1.0)
    progress = pacer.as_json()
    assert progress["window"] == "quiet" and progress["ceiling_iops"] == pytest.approx(1_150.0)
    assert set(progress["throttled_seconds"]) >= {"io_waiting"}
    assert progress["samples"] > 0 and progress["pauses"] > 0
    assert progress["pressure"] is not None


def test_the_sampler_derives_the_block_read_rate_and_survives_errors() -> None:
    clock = FakeClock()
    rows = iter(
        [
            SimpleNamespace(io_waiting=2, active=5, blks_read=1_000),
            SimpleNamespace(io_waiting=0, active=1, blks_read=3_000),
        ]
    )

    class Session:
        def execute(self, _statement: object) -> SimpleNamespace:
            clock.now += 0.004
            try:
                return SimpleNamespace(one=lambda row=next(rows): row)
            except StopIteration:
                raise RuntimeError("permission denied") from None

    @contextmanager
    def sessions() -> Iterator[Session]:
        clock.now += 1.0  # checkout and setup are not timed
        yield Session()

    sampler = PressureSampler(sessions, clock=clock)  # type: ignore[arg-type]
    first = sampler()
    assert first == PressureReading(2, 5, None, pytest.approx(4.0))
    clock.now += 0.996  # two seconds after the first read, with the checkout
    second = sampler()
    assert second is not None and second.blks_read_per_second == pytest.approx(1_000.0)
    assert sampler() is None


def test_a_budget_change_keeps_the_time_already_owed() -> None:
    clock = FakeClock()
    governor = IopsGovernor(100.0, clock=clock, sleep=lambda _s: None)
    governor.charge(1_000.0)  # owes 10 s at 100 IOPS; the fake sleep never pays it
    governor.set_budget(10.0)
    # The 10 s still owed stand; the next 10 I/Os add 1 s at the new budget.
    assert governor.charge(10.0) == pytest.approx(11.0)
    assert governor.spent == pytest.approx(1_010.0)
    with pytest.raises(ValueError):
        governor.set_budget(0.0)


def test_unpaced_runs_full_batches_with_no_reading() -> None:
    pacer = CompactionPacer.unpaced(7, sleep=lambda _s: None)
    assert pacer.batch_rows() == 7
    pacer.after_batch(1e6, lambda: None)
    assert pacer.throttled_seconds == 0.0


def test_compactions_own_reads_are_not_pressure() -> None:
    clock = FakeClock()
    reads = PressureReading(io_waiting=0, active=0, blks_read_per_second=2_000.0, probe_ms=1.0)
    pacer = _pacer([IDLE, reads, reads], clock)
    _batch(pacer, clock, 0.0)
    # 6,000 of the 6,000 blocks read in these 3 s were compaction's own.
    clock.now += 3.0
    pacer.after_batch(0.0, lambda: None, blocks_read=6_000.0)
    assert pacer.last is not None and pacer.last.blks_read_per_second == 0.0
    assert pacer.reason != "blks_read"
    # Without its own reads the same rate is someone else's, and it slows down.
    before = pacer.factor
    _batch(pacer, clock, 0.0)
    assert pacer.reason == "blks_read" and pacer.factor == before * 0.5


def test_scaling_respects_the_floor_and_the_maximum() -> None:
    pacer = _pacer([], FakeClock())
    pacer.factor = MIN_FACTOR
    assert pacer.scaled(16_384, 64) == 328
    assert pacer.scaled(50, 64) == 50
    pacer.factor = 1.0
    assert pacer.scaled(5_000, 1_000) == 5_000
