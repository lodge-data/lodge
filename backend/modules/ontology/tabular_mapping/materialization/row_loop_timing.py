"""Named stage timings for the row materialization loop.

``materialize_rows`` is one stage around the whole loop; the work inside it
(source batches, window prefetches, per-row projection, relationship passes and
batch drains) is recorded here as ``materialize_rows.<part>`` so the parts sum
to the loop's wall time. A drain runs inside other parts (a row or a
relationship pass can fill a batch), so its time is recorded once, under
``materialize_rows.drain``, and taken out of the part it ran inside.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from time import perf_counter
from typing import TypeVar

from backend.modules.ontology.tabular_mapping.materialization.progress import add_stage_timing
from backend.modules.ontology.tabular_mapping.materialization.state import MaterializedRows

_T = TypeVar("_T")

STAGE_PREFIX = "materialize_rows."
#: Every part the loop records; each is in the metrics stage contract.
PARTS = (
    "setup",
    "source_batch",
    "prepare_batch",
    "identifier_targets",
    "prefetch_existing",
    "prefetch_window",
    "rows",
    "release_window",
    "relationship_pass",
    "deferred_self_relationships",
    "drain",
)


class RowLoopClock:
    """Accumulates the loop's parts into ``stage_timings_sec`` (a no-op when ``None``)."""

    def __init__(self, stage_timings_sec: dict[str, float] | None) -> None:
        self._timings = stage_timings_sec
        self._drain_seconds = 0.0
        self._created = self.start()

    def _add(self, part: str, seconds: float, items: int | None) -> None:
        if self._timings is not None:
            add_stage_timing(self._timings, STAGE_PREFIX + part, seconds, items=items)

    def start(self) -> tuple[float, float]:
        """A token for ``stop``: now, and the drain time so far."""

        return perf_counter(), self._drain_seconds

    def stop(self, name: str, token: tuple[float, float], *, items: int | None = None) -> None:
        """Record part ``name`` since ``token``, less the drains that ran inside it."""

        started, drained_before = token
        drained = self._drain_seconds - drained_before
        self._add(name, perf_counter() - started - drained, items)

    def add_setup(self) -> None:
        """Record everything since the clock was made as ``setup``."""

        self.stop("setup", self._created)

    @contextmanager
    def part(self, name: str, *, items: int | None = None) -> Iterator[None]:
        """Time one part, less the drains that ran inside it."""

        token = self.start()
        try:
            yield
        finally:
            self.stop(name, token, items=items)

    def next_batch(self, batches: Iterator[_T]) -> _T | None:
        """The next source batch, or ``None`` when exhausted, timed as ``source_batch``.

        Includes the direct-target window the batch iterator loads with it.
        """

        with self.part("source_batch"):
            return next(batches, None)

    def timed_drain(
        self, drain: Callable[[MaterializedRows], None] | None
    ) -> Callable[[MaterializedRows], None] | None:
        """``drain`` recording its time as ``materialize_rows.drain``."""

        if drain is None:
            return None

        def run(result: MaterializedRows) -> None:
            started = perf_counter()
            try:
                drain(result)
            finally:
                elapsed = perf_counter() - started
                self._drain_seconds += elapsed
                self._add("drain", elapsed, None)

        return run


__all__ = ["PARTS", "STAGE_PREFIX", "RowLoopClock"]
