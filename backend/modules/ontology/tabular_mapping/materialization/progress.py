"""Progress and timing helpers for tabular ontology materialization."""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator, Mapping, Sequence
from time import perf_counter, process_time, thread_time
from typing import TYPE_CHECKING, TypeVar

from backend.core.observability.sql_operation_counter import (
    activate_sql_counter,
    sql_counter_snapshot,
)
from backend.modules.ontology.tabular_mapping.materialization.iteration_extrema import (
    IterationExtrema,
)
from backend.modules.ontology.tabular_mapping.materialization.rss_sampler import (
    PROCESS_RSS_SAMPLER as _RSS_SAMPLER,
)
from backend.modules.ontology.tabular_mapping.materialization.rss_sampler import (
    current_rss_mb as _rss_mb,
)

if TYPE_CHECKING:
    from sqlmodel import Session

_TItem = TypeVar("_TItem")
ProgressCallback = Callable[[str, int | None, int | None], None]

_DETAILED_TELEMETRY = os.environ.get("LODGE_MATERIALIZATION_DETAILED_TELEMETRY", "1") != "0"


def activate_stage_sql_counter(*, reset: bool = True) -> None:
    """Start (or retain) the per-run SQL counter in the current worker context.

    The projection runner starts the counter before policy and contract setup.
    The core must retain that counter when it receives the shared timings
    object; resetting it there would silently erase all pre-core SQL evidence.
    """

    if _DETAILED_TELEMETRY and (reset or sql_counter_snapshot() is None):
        activate_sql_counter()


class StageStart(float):
    """Wall-clock start carrying the matching CPU and process-memory sample."""

    cpu_at: float
    thread_cpu_at: float
    rss_at_mb: float
    sql_calls_at: int
    sql_seconds_at: float

    def __new__(cls) -> "StageStart":
        value = super().__new__(cls, perf_counter())
        value.cpu_at = process_time()
        value.thread_cpu_at = thread_time()
        value.rss_at_mb = _rss_mb()
        _RSS_SAMPLER.ensure_started()
        _RSS_SAMPLER.record(float(value), value.rss_at_mb)
        snapshot = sql_counter_snapshot()
        value.sql_calls_at = snapshot[0] if snapshot is not None else 0
        value.sql_seconds_at = snapshot[1] if snapshot is not None else 0.0
        return value


def start_stage() -> float:
    """Capture one coherent wall/CPU/RSS boundary for stage telemetry."""

    return StageStart() if _DETAILED_TELEMETRY else perf_counter()


class StageTimings(dict[str, float]):
    """Cumulative telemetry compatible with the existing seconds mapping."""

    def __init__(self) -> None:
        super().__init__()
        self.cpu_seconds: dict[str, float] = {}
        self.thread_cpu_seconds: dict[str, float] = {}
        self.calls: dict[str, int] = {}
        self.item_counts: dict[str, int] = {}
        self.iteration_seconds = IterationExtrema[float]()
        self.iteration_items = IterationExtrema[int]()
        self.rss_start_mb: dict[str, float] = {}
        self.rss_end_mb: dict[str, float] = {}
        self.rss_peak_mb: dict[str, float] = {}
        self.db_calls: dict[str, int] = {}
        self.db_seconds: dict[str, float] = {}
        self.iteration_db_seconds = IterationExtrema[float]()
        self.source_metrics: dict[str, float] = {}

    def record(
        self,
        stage: str,
        seconds: float,
        *,
        cpu_seconds: float | None = None,
        thread_cpu_seconds: float | None = None,
        calls: int = 1,
        items: int | None = None,
        rss_start_mb: float | None = None,
        rss_end_mb: float | None = None,
        rss_peak_mb: float | None = None,
        db_calls: int | None = None,
        db_seconds: float | None = None,
        seconds_distribution: tuple[float, float, float, float] | None = None,
        items_distribution: tuple[int, int, int, int] | None = None,
        db_seconds_distribution: tuple[float, float, float, float] | None = None,
        accumulate: bool = False,
    ) -> None:
        previous = self.get(stage, 0.0) if accumulate else 0.0
        self[stage] = round(previous + seconds, 6)
        previous_calls = self.calls.get(stage, 0) if accumulate else 0
        self.calls[stage] = previous_calls + calls
        self.iteration_seconds.record(
            stage,
            seconds_distribution or (seconds, seconds, seconds, seconds),
            accumulate=accumulate,
        )
        if cpu_seconds is not None:
            previous_cpu = self.cpu_seconds.get(stage, 0.0) if accumulate else 0.0
            self.cpu_seconds[stage] = round(previous_cpu + cpu_seconds, 6)
        if thread_cpu_seconds is not None:
            previous_thread_cpu = self.thread_cpu_seconds.get(stage, 0.0) if accumulate else 0.0
            self.thread_cpu_seconds[stage] = round(previous_thread_cpu + thread_cpu_seconds, 6)
        if items is not None:
            previous_items = self.item_counts.get(stage, 0) if accumulate else 0
            self.item_counts[stage] = previous_items + items
            self.iteration_items.record(
                stage,
                items_distribution or (items, items, items, items),
                accumulate=accumulate,
            )
        if rss_start_mb is not None and stage not in self.rss_start_mb:
            self.rss_start_mb[stage] = round(rss_start_mb, 3)
        if rss_end_mb is not None:
            self.rss_end_mb[stage] = round(rss_end_mb, 3)
        if rss_peak_mb is not None:
            self.rss_peak_mb[stage] = round(max(self.rss_peak_mb.get(stage, 0.0), rss_peak_mb), 3)
        if db_calls is not None:
            previous_db_calls = self.db_calls.get(stage, 0) if accumulate else 0
            self.db_calls[stage] = previous_db_calls + db_calls
        if db_seconds is not None:
            previous_db_seconds = self.db_seconds.get(stage, 0.0) if accumulate else 0.0
            self.db_seconds[stage] = round(previous_db_seconds + db_seconds, 6)
            self.iteration_db_seconds.record(
                stage,
                db_seconds_distribution or (db_seconds, db_seconds, db_seconds, db_seconds),
                accumulate=accumulate,
            )

    def payload(self) -> dict[str, object]:
        return {
            "seconds": {name: round(value, 3) for name, value in self.items_by_time()},
            "cpu_seconds": dict(sorted(self.cpu_seconds.items())),
            "thread_cpu_seconds": dict(sorted(self.thread_cpu_seconds.items())),
            "calls": dict(sorted(self.calls.items())),
            "items": dict(sorted(self.item_counts.items())),
            "iteration_seconds": self.iteration_seconds.payload(),
            "iteration_items": self.iteration_items.payload(),
            "rss_start_mb": dict(sorted(self.rss_start_mb.items())),
            "rss_end_mb": dict(sorted(self.rss_end_mb.items())),
            "rss_peak_mb": dict(sorted(self.rss_peak_mb.items())),
            "db_calls": dict(sorted(self.db_calls.items())),
            "db_seconds": dict(sorted(self.db_seconds.items())),
            "iteration_db_seconds": self.iteration_db_seconds.payload(),
            "source": dict(sorted(self.source_metrics.items())),
        }

    def record_source_metric(self, name: str, value: float, *, accumulate: bool = True) -> None:
        """Record one bounded source counter or duration."""
        if not name or value < 0:
            return
        previous = self.source_metrics.get(name, 0.0) if accumulate else 0.0
        self.source_metrics[name] = round(previous + value, 6)

    def items_by_time(self) -> list[tuple[str, float]]:
        return sorted(self.items(), key=lambda item: (-item[1], item[0]))


def stage_timings_payload(stage_timings: Mapping[str, float]) -> dict[str, object]:
    if isinstance(stage_timings, StageTimings):
        return stage_timings.payload()
    return {
        "seconds": {
            name: round(seconds, 3)
            for name, seconds in sorted(stage_timings.items(), key=lambda item: (-item[1], item[0]))
        }
    }


def report_chunked(
    callback: ProgressCallback | None,
    stage: str,
    items: Sequence[_TItem],
    chunk_size: int,
) -> Iterator[Sequence[_TItem]]:
    """Yield ``items`` in chunks, reporting progress around each one.

    Every report is also the run's cancellation probe (``record_progress``
    checks before it writes), so the guarantee this helper gives a long
    stage is: one probe before the first chunk and one after every chunk —
    a cancel is observed within one chunk's work instead of one stage's.
    This is THE chunk-iteration idiom for materialization stages; add new
    long loops through it rather than hand-rolling the range arithmetic.
    """
    total = len(items)
    report_progress(callback, stage, 0, total)
    for start in range(0, total, chunk_size):
        chunk = items[start : start + chunk_size]
        yield chunk
        report_progress(callback, stage, min(start + len(chunk), total), total)


# A queued-worker-only fenced commit (see ``backend.workers.tabular_materialization``)
# verifies the lease, commits without ORM expiry, flushes the now-durable
# deferred events, and reapplies the SET LOCAL run timeouts.
# ``None`` — every other caller — keeps the single-transaction behavior.
PhaseCheckpoint = Callable[[], None]

# Execute one independently committable, idempotent write through the queued
# worker's exact run-lease fence. The worker owns session creation, timeouts,
# tenant context, token verification, row locking, and commit; materialization
# supplies only the bounded database operation.
FencedSideWrite = Callable[[Callable[["Session"], None]], None]


def record_stage_timing(
    stage_timings_sec: dict[str, float],
    stage_name: str,
    started_at: float,
    *,
    cpu_started_at: float | None = None,
    thread_cpu_started_at: float | None = None,
    items: int | None = None,
) -> None:
    elapsed = perf_counter() - started_at
    if isinstance(stage_timings_sec, StageTimings):
        sampled_start = started_at if isinstance(started_at, StageStart) else None
        stage_timings_sec.record(
            stage_name,
            elapsed,
            cpu_seconds=(
                process_time()
                - (
                    cpu_started_at
                    if cpu_started_at is not None
                    else sampled_start.cpu_at
                    if sampled_start is not None
                    else process_time()
                )
                if cpu_started_at is not None or sampled_start is not None
                else None
            ),
            thread_cpu_seconds=_thread_cpu_elapsed(sampled_start, thread_cpu_started_at),
            items=items,
            rss_start_mb=(sampled_start.rss_at_mb if sampled_start is not None else None),
            rss_end_mb=(_rss_mb() if sampled_start is not None else None),
            rss_peak_mb=(
                _RSS_SAMPLER.peak_since(float(sampled_start), _rss_mb())
                if sampled_start is not None
                else None
            ),
            db_calls=_stage_db_calls(sampled_start),
            db_seconds=_stage_db_seconds(sampled_start),
        )
        return
    stage_timings_sec[stage_name] = round(elapsed, 6)


def add_stage_timing(
    stage_timings_sec: dict[str, float],
    stage_name: str,
    elapsed_sec: float,
    *,
    cpu_seconds: float | None = None,
    thread_cpu_seconds: float | None = None,
    calls: int = 1,
    items: int | None = None,
    rss_start_mb: float | None = None,
    rss_end_mb: float | None = None,
    rss_peak_mb: float | None = None,
    db_calls: int | None = None,
    db_seconds: float | None = None,
) -> None:
    if isinstance(stage_timings_sec, StageTimings):
        stage_timings_sec.record(
            stage_name,
            elapsed_sec,
            cpu_seconds=cpu_seconds,
            thread_cpu_seconds=thread_cpu_seconds,
            calls=calls,
            items=items,
            rss_start_mb=rss_start_mb,
            rss_end_mb=rss_end_mb,
            rss_peak_mb=rss_peak_mb,
            db_calls=db_calls,
            db_seconds=db_seconds,
            accumulate=True,
        )
        return
    stage_timings_sec[stage_name] = round(
        stage_timings_sec.get(stage_name, 0.0) + elapsed_sec,
        6,
    )


def add_stage_sample(
    stage_timings_sec: dict[str, float],
    stage_name: str,
    started_at: float,
    *,
    cpu_started_at: float | None = None,
    thread_cpu_started_at: float | None = None,
    items: int | None = None,
) -> None:
    """Accumulate a repeated stage call with coherent CPU and RSS samples."""

    sampled_start = started_at if isinstance(started_at, StageStart) else None
    add_stage_timing(
        stage_timings_sec,
        stage_name,
        perf_counter() - started_at,
        cpu_seconds=(
            process_time()
            - (
                cpu_started_at
                if cpu_started_at is not None
                else sampled_start.cpu_at
                if sampled_start is not None
                else process_time()
            )
            if cpu_started_at is not None or sampled_start is not None
            else None
        ),
        thread_cpu_seconds=_thread_cpu_elapsed(sampled_start, thread_cpu_started_at),
        items=items,
        rss_start_mb=(sampled_start.rss_at_mb if sampled_start is not None else None),
        rss_end_mb=(_rss_mb() if sampled_start is not None else None),
        rss_peak_mb=(
            _RSS_SAMPLER.peak_since(float(sampled_start), _rss_mb())
            if sampled_start is not None
            else None
        ),
        db_calls=_stage_db_calls(sampled_start),
        db_seconds=_stage_db_seconds(sampled_start),
    )


def _stage_db_calls(started_at: StageStart | None) -> int | None:
    snapshot = sql_counter_snapshot()
    if started_at is None or snapshot is None:
        return None
    return snapshot[0] - started_at.sql_calls_at


def _thread_cpu_elapsed(
    started_at: StageStart | None, explicit_started_at: float | None
) -> float | None:
    if explicit_started_at is not None:
        return max(thread_time() - explicit_started_at, 0.0)
    if started_at is None:
        return None
    return max(thread_time() - started_at.thread_cpu_at, 0.0)


def _stage_db_seconds(started_at: StageStart | None) -> float | None:
    snapshot = sql_counter_snapshot()
    if started_at is None or snapshot is None:
        return None
    return snapshot[1] - started_at.sql_seconds_at


def record_nested_stage_timings(
    stage_timings_sec: dict[str, float],
    namespace: str,
    timings: Mapping[str, float],
    *,
    accumulate: bool = True,
) -> None:
    for stage_name, elapsed_sec in timings.items():
        nested_name = f"{namespace}.{stage_name}"
        if isinstance(stage_timings_sec, StageTimings):
            nested = timings if isinstance(timings, StageTimings) else None
            stage_timings_sec.record(
                nested_name,
                elapsed_sec,
                cpu_seconds=(nested.cpu_seconds.get(stage_name) if nested is not None else None),
                thread_cpu_seconds=(
                    nested.thread_cpu_seconds.get(stage_name) if nested is not None else None
                ),
                calls=nested.calls.get(stage_name, 1) if nested is not None else 1,
                items=(nested.item_counts.get(stage_name) if nested is not None else None),
                rss_start_mb=(nested.rss_start_mb.get(stage_name) if nested is not None else None),
                rss_end_mb=(nested.rss_end_mb.get(stage_name) if nested is not None else None),
                rss_peak_mb=(nested.rss_peak_mb.get(stage_name) if nested is not None else None),
                db_calls=nested.db_calls.get(stage_name) if nested is not None else None,
                db_seconds=(nested.db_seconds.get(stage_name) if nested is not None else None),
                seconds_distribution=(
                    nested.iteration_seconds.get(stage_name) if nested is not None else None
                ),
                items_distribution=(
                    nested.iteration_items.get(stage_name) if nested is not None else None
                ),
                db_seconds_distribution=(
                    nested.iteration_db_seconds.get(stage_name) if nested is not None else None
                ),
                accumulate=accumulate,
            )
        else:
            stage_timings_sec[nested_name] = elapsed_sec


def report_progress(
    callback: ProgressCallback | None,
    stage: str,
    rows_processed: int | None,
    rows_total: int | None,
) -> None:
    if callback is not None:
        callback(stage, rows_processed, rows_total)


def instrument_progress_callback(
    callback: ProgressCallback | None,
    stage_timings_sec: dict[str, float],
) -> ProgressCallback | None:
    """Measure progress/cancellation side transactions across the whole run."""

    if callback is None:
        return None

    def measured(stage: str, rows_processed: int | None, rows_total: int | None) -> None:
        started = start_stage()
        cpu_started = process_time()
        callback(stage, rows_processed, rows_total)
        add_stage_sample(
            stage_timings_sec,
            "runtime.progress_and_cancel_probe",
            started,
            cpu_started_at=cpu_started,
            items=1,
        )

    return measured


__all__ = [
    "PhaseCheckpoint",
    "FencedSideWrite",
    "ProgressCallback",
    "StageTimings",
    "StageStart",
    "activate_stage_sql_counter",
    "add_stage_timing",
    "add_stage_sample",
    "instrument_progress_callback",
    "record_nested_stage_timings",
    "record_stage_timing",
    "report_chunked",
    "report_progress",
    "stage_timings_payload",
    "start_stage",
]
