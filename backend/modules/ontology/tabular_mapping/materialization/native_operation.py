"""Safe, durable attribution for native relationship operations."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from enum import StrEnum
from time import perf_counter
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from backend.modules.ontology.tabular_mapping.materialization.native_store import (
        NativeReductionStore,
    )

_NOTE_PREFIX = "lodge native operation: "
_CLEANUP_NOTE_PREFIX = "lodge native cleanup also failed: "


class NativeOperation(StrEnum):
    RELATIONSHIP_SOURCE_SPOOL = "relationship.source_spool"
    RELATIONSHIP_SOURCE_SPOOL_FINALIZE = "relationship.source_spool_finalize"
    RELATIONSHIP_SOURCE_COVERAGE = "relationship.source_coverage"
    RELATIONSHIP_OBSERVATIONS_BUILD = "relationship.observations_build"
    RELATIONSHIP_OBSERVATIONS_VALIDATE = "relationship.observations_validate"
    RELATIONSHIP_UNRESOLVED_TARGETS = "relationship.unresolved_targets"
    RELATIONSHIP_SUPERSEDED_ROWS = "relationship.superseded_rows"
    RELATIONSHIP_BUNDLE_FOLD = "relationship.bundle_fold"
    RELATIONSHIP_BUNDLE_DRAIN = "relationship.bundle_drain"
    SOURCE_DIMENSION_FALLBACK_RESET = "relationship.source_dimension.fallback_reset"
    SOURCE_DIMENSION_PAGE_CREATE = "relationship.source_dimension.page_create"
    SOURCE_DIMENSION_PAGE_APPEND = "relationship.source_dimension.page_append"
    TARGET_REQUEST_KEYS_SELECT = "relationship.target_dimension.request_keys_select"
    TARGET_REQUEST_KEYS_DRAIN = "relationship.target_dimension.request_keys_drain"
    TARGET_DIMENSION_PAGE_CREATE = "relationship.target_dimension.page_create"
    TARGET_DIMENSION_PAGE_APPEND = "relationship.target_dimension.page_append"
    TARGET_DIMENSION_JOIN = "relationship.target_dimension.join"
    REQUESTED_DIMENSION_PAGE_CREATE = "relationship.requested_dimension.page_create"
    REQUESTED_DIMENSION_PAGE_APPEND = "relationship.requested_dimension.page_append"
    JOIN_TARGET_MATCH_SELECT = "relationship.join_target.match_select"
    JOIN_TARGET_MATCH_DRAIN = "relationship.join_target.match_drain"
    JOIN_TARGET_PAGE_CREATE = "relationship.join_target.page_create"
    JOIN_TARGET_PAGE_APPEND = "relationship.join_target.page_append"


def execute_native(
    store: NativeReductionStore,
    operation: NativeOperation,
    statement: str,
    parameters: Sequence[Any] | None = None,
) -> Any:
    """Execute SQL while exposing only a code-owned operation on failure."""

    def execute() -> Any:
        if parameters is None:
            return store.execute(statement)
        return store.execute(statement, parameters)

    return run_native(operation, execute)


def run_native(operation: NativeOperation, call: Callable[[], Any]) -> Any:
    """Run a native operation whose executor has a specialized interface."""

    started = perf_counter()
    try:
        return call()
    except BaseException as exc:
        _annotate(exc, operation, started)
        raise


@contextmanager
def iter_native_batches(
    result: Any,
    operation: NativeOperation,
    *,
    batch_size: int,
) -> Iterator[Iterator[Any]]:
    """Own a native Arrow reader and attribute its materialization failures."""

    started = perf_counter()
    reader = None
    failure: BaseException | None = None
    try:
        reader = result.to_arrow_reader(batch_size=batch_size)
        yield _read_native_batches(reader, operation, started)
    except BaseException as exc:
        failure = exc
        if reader is None:
            _annotate(exc, operation, started)
        raise
    finally:
        if reader is not None:
            try:
                reader.close()
            except BaseException as cleanup_error:
                if failure is None:
                    _annotate(cleanup_error, operation, started)
                    raise
                if isinstance(failure, GeneratorExit):
                    raise cleanup_error from None
                add_native_cleanup_failure_note(failure, cleanup_error)


def _read_native_batches(reader: Any, operation: NativeOperation, started: float) -> Iterator[Any]:
    while True:
        try:
            yield reader.read_next_batch()
        except StopIteration:
            return
        except BaseException as exc:
            _annotate(exc, operation, started)
            raise


def native_failure_message(exc: Exception) -> str:
    """Return validated native attribution instead of unsafe exception text."""

    for note in reversed(getattr(exc, "__notes__", ())):
        if not note.startswith(_NOTE_PREFIX):
            continue
        operation_and_time = note.removeprefix(_NOTE_PREFIX)
        operation, separator, elapsed = operation_and_time.partition("; elapsed_ms=")
        try:
            NativeOperation(operation)
        except ValueError:
            continue
        if separator and elapsed.isdigit():
            return f"native operation {operation} failed after {elapsed} ms ({type(exc).__name__})"
    return str(exc)


def _annotate(exc: BaseException, operation: NativeOperation, started: float) -> None:
    elapsed_ms = max(0, int((perf_counter() - started) * 1_000))
    exc.add_note(f"{_NOTE_PREFIX}{operation.value}; elapsed_ms={elapsed_ms}")


def add_native_cleanup_failure_note(primary: BaseException, cleanup_error: BaseException) -> None:
    """Record cleanup failure without exposing its potentially sensitive text."""

    primary.add_note(f"{_CLEANUP_NOTE_PREFIX}{type(cleanup_error).__name__}")


__all__ = [
    "NativeOperation",
    "add_native_cleanup_failure_note",
    "execute_native",
    "iter_native_batches",
    "native_failure_message",
    "run_native",
]
