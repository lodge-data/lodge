"""Bounded in-process measurements for the detached property-index worker."""

from __future__ import annotations

import logging
import threading
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from time import perf_counter, thread_time
from typing import Callable

import psutil
from sqlalchemy.exc import SQLAlchemyError

from backend.core.observability.sql_operation_counter import (
    activate_sql_counter,
    reset_sql_counter,
    sql_counter_snapshot,
)
from backend.core.runtime.heartbeat import RunDeadlineExceeded
from backend.core.runtime.lease import RunLeaseLost
from backend.core.runtime.progress import RunCancellationRequested
from backend.modules.ontology.property_values.write_metrics import PropertyWriteMetrics
from backend.modules.ontology.tabular_mapping.property_index_runs import (
    PropertyIndexCancelled,
)

logger = logging.getLogger(__name__)

_MIB = 1024 * 1024
_RSS_SAMPLE_SECONDS = 0.25
_STAGES = frozenset(
    {
        "load_entity_page",
        "load_run_state",
        "indexing_properties",
        "index_typed_property_values",
        "commit_page",
        "publish_stage_boundary",
        "publish_page_progress",
        "terminal_success_transition",
        "terminal_failure_transition",
        "terminal_cancel_transition",
    }
)


class PropertyIndexTelemetry:
    """One run's fixed-cardinality cumulative stage measurements.

    Only aggregate numbers are retained. Memory use therefore depends on the
    number of named stages, not on pages, entities, properties, or SQL calls.
    """

    def __init__(
        self,
        *,
        active_publisher: Callable[[Mapping[str, object]], None] | None = None,
        sample_seconds: float = _RSS_SAMPLE_SECONDS,
        publish_seconds: float = 15.0,
    ) -> None:
        self.property_writes = PropertyWriteMetrics()
        self.recovery: dict[str, object] = {}
        self.seconds: dict[str, float] = {}
        self.cpu_seconds: dict[str, float] = {}
        self.calls: dict[str, int] = {}
        self.failed_calls: dict[str, int] = {}
        self.items: dict[str, int] = {}
        self.pages: dict[str, int] = {}
        self.attempted_items: dict[str, int] = {}
        self.attempted_pages: dict[str, int] = {}
        self.process_rss_start_mb: dict[str, float] = {}
        self.process_rss_end_mb: dict[str, float] = {}
        self.process_rss_peak_mb: dict[str, float] = {}
        self.db_calls: dict[str, int] = {}
        self.db_seconds: dict[str, float] = {}
        self.publication_failed_calls = 0
        self.last_publication_error: str | None = None
        self._process = psutil.Process()
        self._lock = threading.Lock()
        self._publishing_lock = threading.Lock()
        self._active_stage: str | None = None
        self._active_started = 0.0
        self._loaded = False
        self._active_publisher = active_publisher
        self._sample_seconds = sample_seconds
        self._publish_seconds = publish_seconds
        self._last_publish = perf_counter()
        self._publisher_error: BaseException | None = None
        self._stop = threading.Event()
        self._sampler = threading.Thread(
            target=self._sample_until_stopped,
            name="property-index-rss-sampler",
            daemon=True,
        )
        activate_sql_counter()
        self._sampler.start()

    def load(self, payload: object) -> None:
        """Restore prior-attempt totals once so resume never erases evidence."""

        with self._lock:
            if self._loaded:
                return
            self._loaded = True
            if not isinstance(payload, Mapping):
                return
            self.property_writes.load(payload.get("property_operations"))
            if isinstance(payload.get("recovery"), Mapping):
                self.recovery = dict(payload["recovery"])
            publication = payload.get("publication")
            if isinstance(publication, Mapping):
                failures = publication.get("failed_calls")
                if isinstance(failures, int) and failures >= 0:
                    self.publication_failed_calls += failures
                last_error = publication.get("last_error")
                if isinstance(last_error, str):
                    self.last_publication_error = last_error[:500]
            for field_name in (
                "seconds",
                "cpu_seconds",
                "process_rss_start_mb",
                "process_rss_end_mb",
                "process_rss_peak_mb",
                "db_seconds",
            ):
                self._load_numbers(payload, field_name, float)
            for field_name in (
                "calls",
                "failed_calls",
                "items",
                "pages",
                "attempted_items",
                "attempted_pages",
                "db_calls",
            ):
                self._load_numbers(payload, field_name, int)

    def _load_numbers(
        self,
        payload: Mapping[object, object],
        field_name: str,
        number_type: type[float] | type[int],
    ) -> None:
        values = payload.get(field_name)
        target = getattr(self, field_name)
        if not isinstance(values, Mapping) or not isinstance(target, dict):
            return
        for stage in _STAGES:
            value = values.get(stage)
            if isinstance(value, (int, float)) and value >= 0:
                target[stage] = target.get(stage, number_type(0)) + number_type(value)

    @contextmanager
    def stage(
        self, name: str, *, items: int | Callable[[], int] = 0, pages: int = 0
    ) -> Iterator[None]:
        if name not in _STAGES:
            raise ValueError(f"unsupported property-index telemetry stage: {name}")
        started = perf_counter()
        cpu_started = thread_time()
        rss_started = self._rss_mb()
        sql_started = sql_counter_snapshot() or (0, 0.0)
        with self._lock:
            self._active_stage = name
            self._active_started = started
            self.process_rss_peak_mb[name] = max(
                self.process_rss_peak_mb.get(name, 0.0), rss_started
            )
            self.attempted_items[name] = self.attempted_items.get(name, 0) + (
                items() if callable(items) else items
            )
            self.attempted_pages[name] = self.attempted_pages.get(name, 0) + pages
        succeeded = False
        try:
            yield
            succeeded = True
        finally:
            rss_finished = self._rss_mb()
            sql_finished = sql_counter_snapshot() or sql_started
            with self._lock:
                self.seconds[name] = self.seconds.get(name, 0.0) + perf_counter() - started
                self.cpu_seconds[name] = (
                    self.cpu_seconds.get(name, 0.0) + thread_time() - cpu_started
                )
                self.calls[name] = self.calls.get(name, 0) + 1
                if succeeded:
                    self.items[name] = self.items.get(name, 0) + (
                        items() if callable(items) else items
                    )
                    self.pages[name] = self.pages.get(name, 0) + pages
                else:
                    self.failed_calls[name] = self.failed_calls.get(name, 0) + 1
                self.process_rss_start_mb.setdefault(name, rss_started)
                self.process_rss_end_mb[name] = rss_finished
                self.process_rss_peak_mb[name] = max(self.process_rss_peak_mb[name], rss_finished)
                self.db_calls[name] = self.db_calls.get(name, 0) + max(
                    0, sql_finished[0] - sql_started[0]
                )
                self.db_seconds[name] = self.db_seconds.get(name, 0.0) + max(
                    0.0, sql_finished[1] - sql_started[1]
                )
                self._active_stage = None

    def close(self) -> None:
        self._stop.set()
        self._sampler.join(timeout=2 * self._sample_seconds)
        with self._publishing_lock:
            pass
        reset_sql_counter()

    @contextmanager
    def persistence_fence(self) -> Iterator[None]:
        """Serialize a foreground run-row write with sampled active writes."""

        with self._publishing_lock:
            yield

    def raise_publisher_error(self) -> None:
        with self._lock:
            error = self._publisher_error
        if error is not None:
            raise error

    def payload(self, *, include_active: bool = False) -> dict[str, object]:
        with self._lock:
            payload: dict[str, object] = {
                "property_operations": self.property_writes.payload(),
                "recovery": dict(self.recovery),
                "seconds": _rounded(self.seconds),
                "cpu_seconds": _rounded(self.cpu_seconds),
                "calls": dict(sorted(self.calls.items())),
                "failed_calls": dict(sorted(self.failed_calls.items())),
                "items": dict(sorted(self.items.items())),
                "pages": dict(sorted(self.pages.items())),
                "attempted_items": dict(sorted(self.attempted_items.items())),
                "attempted_pages": dict(sorted(self.attempted_pages.items())),
                "process_rss_start_mb": _rounded(self.process_rss_start_mb, digits=3),
                "process_rss_end_mb": _rounded(self.process_rss_end_mb, digits=3),
                "process_rss_peak_mb": _rounded(self.process_rss_peak_mb, digits=3),
                "db_calls": dict(sorted(self.db_calls.items())),
                "db_seconds": _rounded(self.db_seconds),
                "publication": {
                    "failed_calls": self.publication_failed_calls,
                    "last_error": self.last_publication_error,
                },
            }
            if include_active and self._active_stage is not None:
                payload["active"] = {
                    "stage": self._active_stage,
                    "seconds": round(perf_counter() - self._active_started, 6),
                    "process_rss_mb": round(self._rss_mb(), 3),
                }
            return payload

    def _rss_mb(self) -> float:
        return self._process.memory_info().rss / _MIB

    def _sample_until_stopped(self) -> None:
        while not self._stop.wait(self._sample_seconds):
            rss_mb = self._rss_mb()
            publish = False
            with self._lock:
                if self._active_stage is not None:
                    self.process_rss_peak_mb[self._active_stage] = max(
                        self.process_rss_peak_mb.get(self._active_stage, 0.0), rss_mb
                    )
                    publish = (
                        self._active_publisher is not None
                        and self._publisher_error is None
                        and perf_counter() - self._last_publish >= self._publish_seconds
                    )
                    if publish:
                        self._last_publish = perf_counter()
            if publish and self._active_publisher is not None:
                try:
                    with self._publishing_lock:
                        self._active_publisher(self.payload(include_active=True))
                except BaseException as exc:
                    if _propagates_from_publisher(exc):
                        with self._lock:
                            self._publisher_error = exc
                    else:
                        logger.warning(
                            "Transient property-index telemetry publication failed",
                            exc_info=True,
                        )
                        with self._lock:
                            self.publication_failed_calls += 1
                            self.last_publication_error = f"{type(exc).__name__}: {exc}"[:500]


def _rounded(values: dict[str, float], *, digits: int = 6) -> dict[str, float]:
    return {name: round(value, digits) for name, value in sorted(values.items())}


def _propagates_from_publisher(exc: BaseException) -> bool:
    return isinstance(
        exc,
        (
            RunLeaseLost,
            RunCancellationRequested,
            RunDeadlineExceeded,
            PropertyIndexCancelled,
            SQLAlchemyError,
            MemoryError,
            RecursionError,
        ),
    ) or not isinstance(exc, Exception)


__all__ = ["PropertyIndexTelemetry"]
