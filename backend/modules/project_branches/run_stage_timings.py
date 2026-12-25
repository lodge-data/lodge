"""Per-stage wall and database time for one project-branch run.

Branch workers have no Prometheus ingress, so the worker accumulates stage
timings in memory and persists them inside ``progress.stage_timings`` with the
progress write every batch already makes. ``BranchRunStageCollector``
republishes them from the scraped API.

Attribution is by publish: the wall time and database work since the previous
progress publish belong to the stage being published now. Cancel checks and
the progress writes themselves are timed as their own sections so their round
trips stay visible instead of inflating the stage around them. Accounting is a
few arithmetic operations per statement and per publish; nothing is queried.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from time import perf_counter
from typing import Any

from sqlalchemy import event
from sqlalchemy.engine import Engine

STAGE_TIMING_FIELDS = (
    "seconds",
    "db_seconds",
    "db_calls",
    "db_max_seconds",
    "publishes",
    "records",
)
CHECKPOINT_STAGE = "checkpoint"
PROGRESS_WRITE_STAGE = "progress_write"
#: Time after the last progress publish: the success tail up to completion,
#: or the unwind of a failed, cancelled or deadline-expired run.
TAIL_STAGE = "after_last_progress"

_ACTIVE: ContextVar[BranchRunStageTimer | None] = ContextVar(
    "project_branch_run_stage_timer", default=None
)
_STARTED_ATTRIBUTE = "_lodge_branch_run_stage_started"


class BranchRunStageTimer:
    """Cumulative per-stage timings, seeded from a previous attempt's row."""

    def __init__(
        self,
        prior: object = None,
        *,
        records: int = 0,
        clock: Callable[[], float] = perf_counter,
    ) -> None:
        self._clock = clock
        self._totals: dict[str, dict[str, float]] = {field: {} for field in STAGE_TIMING_FIELDS}
        if isinstance(prior, Mapping):
            for field in STAGE_TIMING_FIELDS:
                values = prior.get(field)
                if not isinstance(values, Mapping):
                    continue
                for stage, value in values.items():
                    if isinstance(value, (int, float)) and not isinstance(value, bool):
                        self._totals[field][str(stage)] = float(value)
        self._records = records
        self._mark = clock()
        self._section: str | None = None
        self._section_seconds = 0.0
        self._pending_db_seconds = 0.0
        self._pending_db_calls = 0
        self._pending_db_max = 0.0

    def publish(self, stage: str, records: int) -> None:
        """Attribute everything since the previous publish to ``stage``."""

        now = self._clock()
        self._add(stage, "seconds", max(now - self._mark - self._section_seconds, 0.0))
        self._add(stage, "publishes", 1)
        if records > self._records:
            self._add(stage, "records", records - self._records)
            self._records = records
        self._add(stage, "db_seconds", self._pending_db_seconds)
        self._add(stage, "db_calls", self._pending_db_calls)
        self._raise_max(stage, self._pending_db_max)
        self._mark = now
        self._section_seconds = 0.0
        self._pending_db_seconds = 0.0
        self._pending_db_calls = 0
        self._pending_db_max = 0.0

    @contextmanager
    def section(self, name: str) -> Iterator[None]:
        """Time a side round trip as its own stage, excluded from the current one."""

        if self._section is not None:
            yield
            return
        started = self._clock()
        self._section = name
        try:
            yield
        finally:
            elapsed = max(self._clock() - started, 0.0)
            self._section = None
            self._section_seconds += elapsed
            self._add(name, "seconds", elapsed)
            self._add(name, "publishes", 1)

    def snapshot(self) -> dict[str, dict[str, float]]:
        return {field: dict(values) for field, values in self._totals.items()}

    @contextmanager
    def measuring(self, bind: object) -> Iterator[None]:
        """Time this context's statements on ``bind`` for the duration of the block.

        The listeners are engine-wide, so they only count statements executed
        in the context that entered this block; concurrent runs in the same
        worker process, and the lease heartbeat thread, are not attributed.
        """

        if not isinstance(bind, Engine):
            yield
            return
        token = _ACTIVE.set(self)
        event.listen(bind, "before_cursor_execute", self._statement_started)
        event.listen(bind, "after_cursor_execute", self._statement_finished)
        event.listen(bind, "handle_error", self._statement_failed)
        try:
            yield
        finally:
            event.remove(bind, "before_cursor_execute", self._statement_started)
            event.remove(bind, "after_cursor_execute", self._statement_finished)
            event.remove(bind, "handle_error", self._statement_failed)
            _ACTIVE.reset(token)

    def record_statement(self, seconds: float) -> None:
        seconds = max(seconds, 0.0)
        if self._section is not None:
            self._add(self._section, "db_seconds", seconds)
            self._add(self._section, "db_calls", 1)
            self._raise_max(self._section, seconds)
            return
        self._pending_db_seconds += seconds
        self._pending_db_calls += 1
        if seconds > self._pending_db_max:
            self._pending_db_max = seconds

    def _statement_started(self, *args: Any) -> None:
        if _ACTIVE.get() is self:
            setattr(args[4], _STARTED_ATTRIBUTE, (self, self._clock()))

    def _statement_finished(self, *args: Any) -> None:
        self._finish(args[4])

    def _statement_failed(self, exception_context: Any) -> None:
        context = exception_context.execution_context
        if context is not None:
            self._finish(context)

    def _finish(self, context: object) -> None:
        measurement = getattr(context, _STARTED_ATTRIBUTE, None)
        if measurement is None or measurement[0] is not self:
            return
        setattr(context, _STARTED_ATTRIBUTE, None)
        self.record_statement(self._clock() - measurement[1])

    def _add(self, stage: str, field: str, value: float) -> None:
        values = self._totals[field]
        values[stage] = values.get(stage, 0.0) + value

    def _raise_max(self, stage: str, seconds: float) -> None:
        values = self._totals["db_max_seconds"]
        if seconds > values.get(stage, 0.0):
            values[stage] = seconds
        else:
            values.setdefault(stage, 0.0)


__all__ = [
    "CHECKPOINT_STAGE",
    "PROGRESS_WRITE_STAGE",
    "STAGE_TIMING_FIELDS",
    "TAIL_STAGE",
    "BranchRunStageTimer",
]
