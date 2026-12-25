"""Cancellation contract for long PostgreSQL target hydration queries."""

from __future__ import annotations

import threading

import pytest

from backend.modules.ontology.tabular_mapping.materialization import target_query


def test_query_is_cancelled_and_original_lifecycle_error_escapes(monkeypatch) -> None:
    monkeypatch.setattr(target_query, "_CANCEL_POLL_SECONDS", 0.0)
    cancelled = threading.Event()

    class DbapiConnection:
        def cancel(self) -> None:
            cancelled.set()

    class Connection:
        connection = DbapiConnection()

    class Session:
        def connection(self) -> Connection:
            return Connection()

        def execute(self, _statement, _parameters):
            assert cancelled.wait(1)
            raise RuntimeError("query cancelled")

    with pytest.raises(ValueError, match="lease lost"):
        target_query.execute_with_cancellation(
            Session(),  # type: ignore[arg-type]
            "SELECT 1",
            {},
            cancellation_probe=lambda: (_ for _ in ()).throw(ValueError("lease lost")),
        )


def test_successful_operation_still_fails_closed_on_concurrent_cancellation(monkeypatch) -> None:
    monkeypatch.setattr(target_query, "_CANCEL_POLL_SECONDS", 0.0)
    probed = threading.Event()

    class DbapiConnection:
        def cancel(self) -> None:
            return None

    class Connection:
        connection = DbapiConnection()

    class Session:
        def connection(self) -> Connection:
            return Connection()

    def probe() -> None:
        probed.set()
        raise ValueError("lease lost after execute")

    def operation() -> str:
        assert probed.wait(1)
        return "apparently successful"

    with pytest.raises(ValueError, match="lease lost after execute"):
        target_query.call_with_cancellation(
            Session(),  # type: ignore[arg-type]
            operation,
            cancellation_probe=probe,
        )
