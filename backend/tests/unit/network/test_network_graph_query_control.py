from __future__ import annotations

import pytest

from backend.api.network.graph_build import GraphQueryControl, GraphRequestCancelled


class _Connection:
    def __init__(self) -> None:
        self.cancelled = False

    def cancel(self) -> None:
        self.cancelled = True


class _Session:
    def __init__(self, connection: _Connection) -> None:
        self._connection = connection

    def connection(self):
        return type(
            "SqlAlchemyConnection",
            (),
            {"connection": type("PoolConnection", (), {"driver_connection": self._connection})()},
        )()


def test_cancel_interrupts_bound_database_connection() -> None:
    connection = _Connection()
    control = GraphQueryControl()

    control.bind(_Session(connection))
    control.cancel()

    assert connection.cancelled is True


def test_cancel_before_bind_prevents_query_from_starting() -> None:
    control = GraphQueryControl()
    control.cancel()

    with pytest.raises(GraphRequestCancelled):
        control.bind(_Session(_Connection()))
