"""Safe operation labels for failures inside DuckDB relationship work."""

from __future__ import annotations

from typing import Any

import duckdb
import pytest

from backend.modules.ontology.tabular_mapping.materialization import native_operation
from backend.modules.ontology.tabular_mapping.materialization.native_dimension_load import (
    _owned_iterator,
    load_dimension,
)
from backend.modules.ontology.tabular_mapping.materialization.native_operation import (
    NativeOperation,
    execute_native,
    native_failure_message,
)
from backend.modules.ontology.tabular_mapping.materialization.row_source import RowSource


class _FailingStore:
    def __init__(self, failure: RuntimeError) -> None:
        self.failure = failure
        self.calls: list[tuple[str, Any]] = []

    def execute(self, statement: str, parameters: Any = None) -> Any:
        self.calls.append((statement, parameters))
        raise self.failure


def test_execute_failure_keeps_exception_identity_and_adds_only_safe_attribution(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    failure = duckdb.OutOfMemoryException("DuckDB Out of Memory")
    store = _FailingStore(failure)
    ticks = iter((10.0, 10.125))
    monkeypatch.setattr(native_operation, "perf_counter", lambda: next(ticks))

    with pytest.raises(duckdb.OutOfMemoryException) as caught:
        execute_native(
            store,
            NativeOperation.RELATIONSHIP_BUNDLE_FOLD,
            "SELECT * FROM customer_secret_table WHERE identity = ?",
            ["customer-secret-value"],
        )

    assert caught.value is failure
    assert type(caught.value) is duckdb.OutOfMemoryException
    message = native_failure_message(caught.value)
    assert message == (
        "native operation relationship.bundle_fold failed after 125 ms (OutOfMemoryException)"
    )
    assert "customer_secret_table" not in message
    assert "customer-secret-value" not in message


def test_batch_materialization_failure_keeps_error_and_drain_label() -> None:
    failure = RuntimeError("DuckDB Out of Memory")

    class Reader:
        def __init__(self) -> None:
            self.closed = False

        def read_next_batch(self) -> Any:
            raise failure

        def close(self) -> None:
            self.closed = True
            raise ValueError("sensitive cleanup detail")

    class Result:
        def __init__(self) -> None:
            self.reader = Reader()

        def to_arrow_reader(self, *, batch_size: int) -> Reader:
            assert batch_size == 5_000
            return self.reader

    result = Result()
    with pytest.raises(RuntimeError) as caught:
        with native_operation.iter_native_batches(
            result,
            NativeOperation.RELATIONSHIP_BUNDLE_DRAIN,
            batch_size=5_000,
        ) as batches:
            next(batches)

    assert caught.value is failure
    assert result.reader.closed is True
    assert caught.value.__notes__[-1] == "lodge native cleanup also failed: ValueError"
    assert "sensitive cleanup detail" not in caught.value.__notes__[-1]
    assert native_failure_message(caught.value).startswith(
        "native operation relationship.bundle_drain failed after "
    )


def test_batch_reader_closes_on_consumer_abort_without_masking_primary_error() -> None:
    primary = RuntimeError("consumer failed")

    class Reader:
        def __init__(self) -> None:
            self.closed = False

        def read_next_batch(self) -> Any:
            return object()

        def close(self) -> None:
            self.closed = True
            raise RuntimeError("close failed")

    reader = Reader()

    class Result:
        def to_arrow_reader(self, *, batch_size: int) -> Reader:
            assert batch_size == 5_000
            return reader

    with pytest.raises(RuntimeError) as caught:
        with native_operation.iter_native_batches(
            Result(), NativeOperation.RELATIONSHIP_BUNDLE_DRAIN, batch_size=5_000
        ) as batches:
            next(batches)
            raise primary

    assert caught.value is primary
    assert reader.closed is True
    assert primary.__notes__ == ["lodge native cleanup also failed: RuntimeError"]


def test_dimension_consumer_failure_closes_upstream_arrow_reader() -> None:
    import pyarrow as pa

    failure = duckdb.OutOfMemoryException("DuckDB Out of Memory")

    class Reader:
        def __init__(self) -> None:
            self.closed = False
            self.read = False

        def read_next_batch(self) -> Any:
            if self.read:
                raise StopIteration
            self.read = True
            return pa.RecordBatch.from_pylist([{"identity": "one"}])

        def close(self) -> None:
            self.closed = True

    reader = Reader()

    class Result:
        def to_arrow_reader(self, *, batch_size: int) -> Reader:
            assert batch_size == 5_000
            return reader

    def records():
        with native_operation.iter_native_batches(
            Result(), NativeOperation.TARGET_REQUEST_KEYS_DRAIN, batch_size=5_000
        ) as batches:
            for batch in batches:
                yield from batch.to_pylist()

    class Connection:
        def register(self, _name: str, _arrow: Any) -> None:
            return None

        def unregister(self, _name: str) -> None:
            return None

    class Store:
        connection = Connection()

        def column_arrow_type(self, _column: str) -> Any:
            return pa.string()

        def execute(self, _statement: str) -> Any:
            raise failure

    with pytest.raises(duckdb.OutOfMemoryException) as caught:
        load_dimension(
            Store(),  # type: ignore[arg-type]
            "lodge_requested_targets_0",
            records(),
            typed_columns=("identity",),
            text_columns=(),
            source_rows=RowSource(count=1, columns=["identity"], factory=lambda: iter(())),
            runtime_prefix="runtime.relationship_target_dimension.requested_distinct",
        )

    assert caught.value is failure
    assert reader.closed is True
    assert native_failure_message(failure).startswith(
        "native operation relationship.requested_dimension.page_create failed after "
    )


def test_dimension_iterator_cleanup_failure_is_not_silently_dropped() -> None:
    primary = RuntimeError("primary")

    class Records:
        def __iter__(self):
            return self

        def __next__(self):
            raise primary

        def close(self) -> None:
            raise ValueError("sensitive cleanup detail")

    with pytest.raises(RuntimeError) as caught:
        with _owned_iterator(Records()) as records:
            next(records)

    assert caught.value is primary
    assert primary.__notes__ == ["lodge native cleanup also failed: ValueError"]


def test_formatter_rejects_unrecognized_or_malformed_exception_notes() -> None:
    failure = RuntimeError("ordinary failure")
    failure.add_note("lodge native operation: customer.dynamic.value; elapsed_ms=4")
    failure.add_note("lodge native operation: relationship.bundle_fold; elapsed_ms=not-a-number")

    assert native_failure_message(failure) == "ordinary failure"
