"""Context-local SQL call and elapsed-time accounting."""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Sequence
from contextvars import ContextVar
from dataclasses import dataclass
from time import perf_counter
from typing import TypeVar

from sqlalchemy import event
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.engine.interfaces import ExceptionContext


@dataclass(slots=True)
class SqlCounter:
    calls: int = 0
    seconds: float = 0.0


_COUNTER: ContextVar[SqlCounter | None] = ContextVar("sql_operation_counter", default=None)
_T = TypeVar("_T")


def activate_sql_counter() -> None:
    _COUNTER.set(SqlCounter())


def reset_sql_counter() -> None:
    """Stop accounting in this context before it returns to a worker pool."""

    _COUNTER.set(None)


def sql_counter_snapshot() -> tuple[int, float] | None:
    counter = _COUNTER.get()
    return None if counter is None else (counter.calls, counter.seconds)


def record_raw_sql_elapsed(seconds: float) -> None:
    counter = _COUNTER.get()
    if counter is not None:
        counter.calls += 1
        counter.seconds += max(seconds, 0.0)


def measured_sql_rows(partitions: Iterable[Sequence[_T]]) -> Iterator[_T]:
    """Account for streamed result fetching without timing the consuming code.

    SQLAlchemy cursor-execute events finish before server-cursor FETCH calls.
    Measure bounded result partitions separately, including driver conversion
    and failed reads. Statement counts remain counts of execute operations.
    The caller owns the result and its cursor lifetime.
    """
    batches = iter(partitions)
    while True:
        counter = _COUNTER.get()
        started = perf_counter() if counter is not None else 0.0
        try:
            batch = next(batches)
        except StopIteration:
            return
        finally:
            if counter is not None:
                counter.seconds += max(perf_counter() - started, 0.0)
        yield from batch


@event.listens_for(Engine, "before_cursor_execute")
def _sql_started(
    _connection: Connection,
    _cursor: object,
    _statement: str,
    _parameters: object,
    context: object,
    _executemany: bool,
) -> None:
    counter = _COUNTER.get()
    if counter is not None:
        setattr(context, "_lodge_sql_started", (counter, perf_counter()))


@event.listens_for(Engine, "after_cursor_execute")
def _sql_finished(
    _connection: Connection,
    _cursor: object,
    _statement: str,
    _parameters: object,
    context: object,
    _executemany: bool,
) -> None:
    measurement = getattr(context, "_lodge_sql_started", None)
    if measurement is not None:
        counter, started = measurement
        counter.calls += 1
        counter.seconds += perf_counter() - started


@event.listens_for(Engine, "handle_error")
def _sql_failed(exception_context: ExceptionContext) -> None:
    context = exception_context.execution_context
    measurement = getattr(context, "_lodge_sql_started", None) if context is not None else None
    if measurement is not None:
        counter, started = measurement
        counter.calls += 1
        counter.seconds += perf_counter() - started


__all__ = [
    "activate_sql_counter",
    "measured_sql_rows",
    "record_raw_sql_elapsed",
    "reset_sql_counter",
    "sql_counter_snapshot",
]
