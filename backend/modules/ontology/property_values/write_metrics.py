"""Fixed-cardinality SQL measurements for property-index pages, without extra queries."""

from __future__ import annotations

import math
import threading
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

from backend.core.observability.sql_operation_counter import sql_counter_snapshot

_OPERATIONS = frozenset(
    {
        "read_existing",
        "read_entities",
        "stage_create",
        "stage_copy",
        "upsert",
        "stage_drop",
        "delete",
        "insert_text",
        "insert_number",
        "insert_parsed",
    }
)
_WRITES = frozenset({"upsert", "delete", "insert_text", "insert_number", "insert_parsed"})
_FIELDS = frozenset(
    {"calls", "failed_calls", "db_calls", "db_seconds", "statement_rows", "committed_rows"}
)
_ACTIVE: ContextVar[PropertyWriteMetrics | None] = ContextVar(
    "property_write_metrics", default=None
)


@dataclass
class _Operation:
    rows: int = 0


class PropertyWriteMetrics:
    """Statement work includes retries; committed rows advance only after page commit.

    Counts describe physical SQL results, not distinct values across attempts.
    A commit whose acknowledgement is lost is not certified by these counters.
    """

    def __init__(self) -> None:
        self._totals: dict[str, dict[str, int | float]] = {}
        self._pending_rows: dict[str, int] = {}
        self._lock = threading.Lock()

    @contextmanager
    def capture(self) -> Iterator[None]:
        self._pending_rows.clear()
        token = _ACTIVE.set(self)
        try:
            yield
        except BaseException:
            self._pending_rows.clear()
            raise
        finally:
            _ACTIVE.reset(token)

    def committed(self) -> None:
        """Called only after the existing transaction commit succeeds."""
        with self._lock:
            for name, rows in self._pending_rows.items():
                total = self._totals[name]
                total["committed_rows"] = total.get("committed_rows", 0) + rows
            self._pending_rows.clear()

    def _record(self, name: str, *, calls: int, seconds: float, rows: int, failed: bool) -> None:
        with self._lock:
            total = self._totals.setdefault(name, {})
            for key, value in {
                "calls": 1,
                "failed_calls": int(failed),
                "db_calls": calls,
                "db_seconds": seconds,
                "statement_rows": rows,
            }.items():
                total[key] = total.get(key, 0) + value
            if name in _WRITES and not failed:
                self._pending_rows[name] = self._pending_rows.get(name, 0) + rows

    def load(self, payload: object) -> None:
        if not isinstance(payload, Mapping):
            return
        with self._lock:
            for name in _OPERATIONS:
                values = payload.get(name)
                if not isinstance(values, Mapping):
                    continue
                for field in _FIELDS:
                    value = values.get(field)
                    if (
                        not isinstance(value, (int, float))
                        or isinstance(value, bool)
                        or not math.isfinite(value)
                        or value < 0
                    ):
                        continue
                    total = self._totals.setdefault(name, {})
                    total[field] = total.get(field, 0) + (
                        float(value) if field == "db_seconds" else int(value)
                    )

    def payload(self) -> dict[str, dict[str, int | float]]:
        with self._lock:
            return {
                name: {
                    key: round(value, 6) if key == "db_seconds" else value
                    for key, value in sorted(values.items())
                }
                for name, values in sorted(self._totals.items())
            }


@contextmanager
def property_write_operation(name: str) -> Iterator[_Operation]:
    if name not in _OPERATIONS:
        raise ValueError("Unsupported property-write measurement category")
    operation = _Operation()
    metrics = _ACTIVE.get()
    if metrics is None:
        yield operation
        return
    started = sql_counter_snapshot() or (0, 0.0)
    failed = True
    try:
        yield operation
        failed = False
    finally:
        finished = sql_counter_snapshot() or started
        metrics._record(
            name,
            calls=max(0, finished[0] - started[0]),
            seconds=max(0.0, finished[1] - started[1]),
            rows=0 if failed else operation.rows,
            failed=failed,
        )
