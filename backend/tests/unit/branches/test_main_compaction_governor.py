"""The compaction I/O governor never lets spend outrun its budget."""

from __future__ import annotations

import uuid

import pytest
from dramatiq.middleware import Interrupt

from backend.core.runtime.actor import guard_run
from backend.core.runtime.contract import FAILURE_INTERRUPTED
from backend.modules.project_branches.compaction_governor import (
    BLOCKS_PER_SEQUENTIAL_IO,
    SLEEP_SLICE_SECONDS,
    IopsGovernor,
    estimated_ios,
)
from backend.tests.support.fake_clock import FakeClock

pytestmark = pytest.mark.unit


def test_estimate_counts_heap_tuple_index_entries_and_sequential_reads() -> None:
    assert estimated_ios(rows=0, index_count=23, blocks_scanned=0, io_per_index_entry=0.4) == 0
    # 23 indexes at the calibrated 0.4 is ~9.2 I/O per row plus the heap tuple:
    # 2,300 IOPS then relabels ~225 rows/s, the calibrated scale.
    per_row = estimated_ios(rows=1, index_count=23, blocks_scanned=0, io_per_index_entry=0.4)
    assert per_row == pytest.approx(10.2)
    assert 2_300 / per_row == pytest.approx(225, rel=0.05)
    assert estimated_ios(
        rows=0, index_count=5, blocks_scanned=BLOCKS_PER_SEQUENTIAL_IO * 4, io_per_index_entry=1
    ) == pytest.approx(4)


@pytest.mark.parametrize("batch_seconds", [0.0, 0.05, 0.4])
def test_cumulative_rate_never_exceeds_the_budget(batch_seconds: float) -> None:
    clock = FakeClock()
    governor = IopsGovernor(690.0, clock=clock, sleep=clock.sleep)
    start = clock.now
    spent = 0.0
    for batch in range(200):
        clock.work(batch_seconds)
        ios = 5_000 * 10.2 if batch % 7 == 0 else 1_234.5
        governor.charge(ios)
        spent += ios
        # Past the first batch, the average over the whole run is within budget.
        assert spent / (clock.now - start + 1e-9) <= 690.0 * (1 + 1e-9) or batch == 0
    assert governor.spent == pytest.approx(spent)
    assert clock.now - start >= spent / 690.0 - 1e-6


def test_work_slower_than_the_budget_is_never_slept() -> None:
    clock = FakeClock()
    governor = IopsGovernor(1_000.0, clock=clock, sleep=clock.sleep)
    for _ in range(50):
        clock.work(1.0)
        assert governor.charge(500.0) == 0.0
    assert clock.sleeps == []


def test_idle_time_earns_at_most_the_burst_allowance() -> None:
    clock = FakeClock()
    governor = IopsGovernor(100.0, burst_seconds=1.0, clock=clock, sleep=clock.sleep)
    governor.charge(100.0)  # one second of budget
    clock.work(3_600.0)  # an hour waiting on locks
    # Without the cap the hour would pay for 360,000 I/Os at once. With it,
    # 1,000 I/Os (10 s of budget) may run only one second ahead.
    assert governor.charge(1_000.0) == pytest.approx(9.0)


def test_budget_must_be_positive() -> None:
    with pytest.raises(ValueError):
        IopsGovernor(0.0)


def test_charge_sleeps_in_slices_and_calls_checkpoint_between_each_one() -> None:
    """At a throttled budget one batch's wait can run minutes; charge must
    slice it so a cancel or a delivered Shutdown is seen within one slice
    instead of only after the whole wait returns."""

    clock = FakeClock()
    governor = IopsGovernor(10.0, clock=clock, sleep=clock.sleep)
    seen_at: list[float] = []
    slept = governor.charge(1_000.0, lambda: seen_at.append(clock.now))
    # 1,000 I/O at 10 IOPS owes 100s, sliced into 20 slices of SLEEP_SLICE_SECONDS.
    assert slept == pytest.approx(100.0)
    assert clock.now == pytest.approx(100.0)
    assert clock.sleeps == pytest.approx([SLEEP_SLICE_SECONDS] * 20)
    # checkpoint ran once per slice, right after it, never after the whole wait.
    assert seen_at == pytest.approx([SLEEP_SLICE_SECONDS * n for n in range(1, 21)])


def test_charge_slicing_leaves_a_partial_final_slice() -> None:
    clock = FakeClock()
    governor = IopsGovernor(100.0, clock=clock, sleep=clock.sleep)
    slept = governor.charge(712.0)  # owes 7.12s: one full slice, one partial
    assert slept == pytest.approx(7.12)
    assert clock.sleeps == pytest.approx([SLEEP_SLICE_SECONDS, 2.12])


def test_charge_slicing_does_not_change_total_wait_or_cumulative_spend() -> None:
    """The pacing math (total sleep, ``spent``, cumulative rate) must be
    identical to the unsliced accounting; slicing only changes how the sleep
    is delivered, never how much of it there is."""

    clock = FakeClock()
    governor = IopsGovernor(4.6, clock=clock, sleep=clock.sleep)  # a throttled day floor
    start = clock.now
    spent = 0.0
    for _ in range(5):
        ios = 50.0
        governor.charge(ios, lambda: None)
        spent += ios
    assert governor.spent == pytest.approx(spent)
    assert clock.now - start >= spent / 4.6 - 1e-6
    assert sum(clock.sleeps) == pytest.approx(clock.now - start)


def test_a_checkpoint_exception_stops_the_sleep_within_one_slice() -> None:
    """The fix's whole point: a cancel, a lost lease, or a delivered Shutdown
    raised from checkpoint must not wait out the rest of a multi-minute
    governor sleep."""

    clock = FakeClock()
    governor = IopsGovernor(1.0, clock=clock, sleep=clock.sleep)  # owes minutes unsliced

    class _Cancelled(Exception):
        pass

    calls = 0

    def checkpoint() -> None:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise _Cancelled()

    with pytest.raises(_Cancelled):
        governor.charge(600.0, checkpoint)  # would owe 600s unsliced
    # Only two slices ran before checkpoint raised -- nowhere near the full wait.
    assert clock.now == pytest.approx(2 * SLEEP_SLICE_SECONDS)
    assert calls == 2


def test_a_dramatiq_interrupt_during_a_long_governor_wait_is_recorded_interrupted() -> None:
    """Reproduces the production bug end to end through guard_run.

    At production's throttled day budget (~4.6 IOPS) a single batch's wait
    ran minutes -- long enough to outlive the worker's stop grace period.
    ``Shutdown``/``TimeLimitExceeded`` are dramatiq's ``Interrupt`` subclasses,
    delivered as async exceptions a thread blocked in one long ``time.sleep``
    would not see until the sleep returned. With slicing, the checkpoint
    between slices sees the interrupt promptly, and guard_run's Interrupt arm
    records ``FAILURE_INTERRUPTED`` -- which recovery.py refunds the run's
    attempt for -- instead of the worker being killed with nothing recorded.
    """

    clock = FakeClock()
    governor = IopsGovernor(4.6, clock=clock, sleep=clock.sleep)

    calls = 0

    def checkpoint() -> None:
        nonlocal calls
        calls += 1
        if calls == 3:
            raise Interrupt("worker shutting down")

    recorded: list[dict[str, object]] = []

    def record_failure(
        *,
        run_id: uuid.UUID,
        lease_token: uuid.UUID,
        message: str,
        failure_kind: str | None = None,
    ) -> None:
        recorded.append(
            {"run_id": run_id, "lease_token": lease_token, "failure_kind": failure_kind}
        )

    run_id, token = uuid.uuid4(), uuid.uuid4()

    def work() -> None:
        # One throttled batch: 2,760 I/O at 4.6 IOPS owes 600s unsliced.
        governor.charge(2_760.0, checkpoint)

    with pytest.raises(Interrupt):
        guard_run(
            run_id=run_id,
            lease_token=token,
            label="main compaction run",
            work=work,
            record_failure=record_failure,
        )
    assert recorded == [
        {"run_id": run_id, "lease_token": token, "failure_kind": FAILURE_INTERRUPTED}
    ]
    # Interrupted within three slices -- nowhere near the full 600s wait a
    # blocked time.sleep would have needed to return on its own.
    assert clock.now == pytest.approx(3 * SLEEP_SLICE_SECONDS)
