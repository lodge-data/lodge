"""Pace Main compaction to a share of the database's I/O budget.

A relabel is random I/O: the heap tuple is rewritten (the label is indexed, so
the update is never HOT) and every index gets a new entry. The whole budget
of a small managed database, 2,300 IOPS, relabels only ~250 rows/s, whatever the
batch shape (docs/architecture/project-branch-layered-main.md). Compaction takes a configured
share of that budget and leaves the rest to foreground traffic.

The governor charges each batch its estimated I/O and sleeps until the
cumulative spend fits the budget. Credit for idle time is capped at
``burst_seconds``, so a run that waited on locks cannot then spend a minute of
saved-up budget in one burst.

At the throttled end of the day budget a single batch's wait can run minutes.
dramatiq delivers a worker ``Shutdown``/``TimeLimitExceeded`` as an async
exception into whatever bytecode the thread is executing; a thread blocked
inside one long ``time.sleep`` does not see it until the sleep returns, which
can outlive the container's stop grace period and get the worker SIGKILLed
mid-sleep with no interruption recorded. ``charge`` therefore sleeps in
``SLEEP_SLICE_SECONDS`` slices and calls ``checkpoint`` between them, so a
cancel, a lost lease, or a delivered ``Interrupt`` is observed within one
slice instead of after the whole wait.

The governor is the hard ceiling. ``CompactionPacer`` (compaction_pacing.py)
lowers its budget under measured database pressure and never raises it above
the ceiling.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field

#: Blocks a sequential heap read fetches per I/O (256 KiB readahead of 8 KiB pages).
BLOCKS_PER_SEQUENTIAL_IO = 32

#: Long sleeps happen in slices this size so a checkpoint between them can see
#: a cancel, a lost lease, or a delivered Shutdown/Interrupt within one slice
#: instead of after the whole wait. Shared with ``compaction_pacing``'s pause.
SLEEP_SLICE_SECONDS = 5.0


def estimated_ios(
    *, rows: int, index_count: int, blocks_scanned: int, io_per_index_entry: float
) -> float:
    """I/Os one batch costs: new heap tuples and index entries, plus the heap it read."""

    rewritten = rows * (1 + index_count * io_per_index_entry)
    return rewritten + blocks_scanned / BLOCKS_PER_SEQUENTIAL_IO


@dataclass
class IopsGovernor:
    """Cumulative pacing: after ``charge``, total I/O / elapsed never exceeds the budget."""

    budget_iops: float
    burst_seconds: float = 1.0
    clock: Callable[[], float] = time.monotonic
    sleep: Callable[[float], None] = time.sleep
    spent: float = field(default=0.0, init=False)
    _started: float = field(default=0.0, init=False)
    #: I/O charged since the budget last changed; the pace is measured over it.
    _window: float = field(default=0.0, init=False)

    def __post_init__(self) -> None:
        if self.budget_iops <= 0:
            raise ValueError("budget_iops must be positive")
        # The clock starts now: the first batch's own work counts toward its pace.
        self._started = self.clock()

    def charge(self, ios: float, checkpoint: Callable[[], None] | None = None) -> float:
        """Account ``ios`` just spent and sleep until the budget allows more.

        The wait sleeps in ``SLEEP_SLICE_SECONDS`` slices, calling
        ``checkpoint`` (if given) after each one, so a long wait at a
        throttled budget does not block a cancel, a lost lease, or a
        delivered Shutdown/Interrupt for its full length. The total time
        slept, and everything charged against the budget, is unchanged by
        slicing. Returns the total slept.
        """

        now = self.clock()
        # Idle time earns at most ``burst_seconds`` of credit.
        earliest_start = now - self._window / self.budget_iops - self.burst_seconds
        if self._started < earliest_start:
            self._started = earliest_start
        self.spent += max(ios, 0.0)
        self._window += max(ios, 0.0)
        wait = self._started + self._window / self.budget_iops - now
        if wait <= 0:
            return 0.0
        remaining = wait
        while remaining > 0:
            step = min(remaining, SLEEP_SLICE_SECONDS)
            self.sleep(step)
            remaining -= step
            if checkpoint is not None:
                checkpoint()
        return wait

    def set_budget(self, budget_iops: float) -> None:
        """Pace later I/O at ``budget_iops``.

        I/O already charged keeps the time it owes; time since it was paid for
        stays idle credit, capped at ``burst_seconds`` as in ``charge``.
        """

        if budget_iops <= 0:
            raise ValueError("budget_iops must be positive")
        if budget_iops == self.budget_iops:
            return
        paid_until = self._started + self._window / self.budget_iops
        self.budget_iops = budget_iops
        self._started = max(paid_until, self.clock() - self.burst_seconds)
        self._window = 0.0


__all__ = [
    "BLOCKS_PER_SEQUENTIAL_IO",
    "IopsGovernor",
    "SLEEP_SLICE_SECONDS",
    "estimated_ios",
]
