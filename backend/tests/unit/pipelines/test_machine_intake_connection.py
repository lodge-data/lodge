"""The broker subscription: acknowledge only what is stored, and survive failures."""

from __future__ import annotations

import copy
import threading
import time
import uuid
from types import SimpleNamespace
from typing import Callable

import pytest

from backend.modules.machine_intake import connection as connection_module
from backend.modules.machine_intake.config import parse_mapping
from backend.modules.machine_intake.connection import SourceConnection
from backend.modules.machine_intake.ingest import BatchResult, IntakeProcessingError
from backend.modules.machine_intake.profiles import machine_cell_profile
from backend.modules.machine_intake.sources import MqttSettings, SourceContext
from backend.tests.support.fake_mqtt import FakeClient

pytestmark = pytest.mark.unit


def _ctx() -> SourceContext:
    return SourceContext(
        id=uuid.uuid4(),
        connector_id=uuid.uuid4(),
        tenant_id=None,
        project_id=uuid.uuid4(),
        name="gateway",
        mapping=parse_mapping(copy.deepcopy(machine_cell_profile())),
    )


def _wait(condition: Callable[[], bool], timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "condition not reached in time"
        time.sleep(0.01)


def _start(host: str = "broker.example.com", **kwargs) -> tuple[SourceConnection, FakeClient]:
    client = FakeClient(**kwargs)
    conn = SourceConnection(
        _ctx(),
        MqttSettings(host=host, username="lodge", tls=True),
        "secret",
        session_factory=lambda: None,  # type: ignore[arg-type,return-value]
        client_factory=lambda client_id: client,
        flush_seconds=0.05,
        flush_messages=100,
        sleep=lambda _seconds: None,
    )
    conn.start()
    return conn, client


def _connect(client: FakeClient) -> None:
    client.on_connect(client, None, None, SimpleNamespace(is_failure=False), None)


@pytest.fixture
def stop_later():
    started: list[SourceConnection] = []
    yield started.append
    for conn in started:
        conn.stop(timeout=5)


def test_it_subscribes_to_what_the_mapping_needs_at_qos_one_with_credentials(stop_later) -> None:
    conn, client = _start()
    stop_later(conn)

    _connect(client)

    assert client.subscribed == [("spBv1.0/#", 1), ("+/+/+/mes/#", 1)]
    assert client.credentials == ("lodge", "secret") and client.tls is True
    assert conn.snapshot()[0] == "connected"


def test_messages_are_acknowledged_only_after_the_batch_is_stored(monkeypatch, stop_later) -> None:
    seen_acks_during_processing: list[int] = []

    def process(_factory, _ctx, deliveries):
        seen_acks_during_processing.append(len(client.acks))
        assert [d.transport for d in deliveries] == ["mqtt"] * len(deliveries)
        return BatchResult()

    monkeypatch.setattr(connection_module, "process_batch", process)
    conn, client = _start()
    stop_later(conn)
    _connect(client)

    for mid in range(1, 4):
        client.deliver("spBv1.0/g/DDATA/n/d", b"{}", mid)
    _wait(lambda: len(client.acks) == 3)

    assert seen_acks_during_processing and seen_acks_during_processing[0] == 0
    assert sorted(client.acks) == [(1, 1), (2, 1), (3, 1)]


def test_a_failed_ledger_write_is_retried_before_the_broker_copy_is_released(
    monkeypatch, stop_later
) -> None:
    attempts = {"count": 0}

    def process(_factory, _ctx, _deliveries):
        attempts["count"] += 1
        if attempts["count"] < 3:
            raise IntakeProcessingError("write failed")
        return BatchResult()

    monkeypatch.setattr(connection_module, "process_batch", process)
    conn, client = _start()
    stop_later(conn)
    _connect(client)

    client.deliver("spBv1.0/g/DDATA/n/d", b"{}", 1)
    _wait(lambda: client.acks == [(1, 1)])

    assert attempts["count"] == 3


def test_a_batch_that_keeps_failing_to_store_is_never_acknowledged(
    monkeypatch, stop_later
) -> None:
    attempts = {"count": 0}

    def process(_factory, _ctx, _deliveries):
        attempts["count"] += 1
        raise IntakeProcessingError("ledger refused the batch")

    monkeypatch.setattr(connection_module, "process_batch", process)
    conn, client = _start()
    stop_later(conn)
    _connect(client)

    client.deliver("spBv1.0/g/DDATA/n/d", b"{}", 1)
    _wait(lambda: attempts["count"] > 5)

    assert client.acks == []


def test_when_the_ledger_is_unreachable_nothing_is_acknowledged_until_it_recovers(
    monkeypatch, stop_later
) -> None:
    attempts = {"count": 0}
    recovered = threading.Event()

    def process(_factory, _ctx, _deliveries):
        attempts["count"] += 1
        if not recovered.is_set():
            raise ConnectionError("database down")
        return BatchResult()

    monkeypatch.setattr(connection_module, "process_batch", process)
    conn, client = _start()
    stop_later(conn)
    _connect(client)

    client.deliver("spBv1.0/g/DDATA/n/d", b"{}", 1)
    # An unreachable ledger is never released, because nothing is stored yet.
    _wait(lambda: attempts["count"] > 5)
    assert client.acks == []

    recovered.set()
    _wait(lambda: client.acks == [(1, 1)])


def test_stopping_applies_what_is_queued_then_disconnects(monkeypatch) -> None:
    gate = threading.Event()
    applied: list[int] = []

    def process(_factory, _ctx, deliveries):
        gate.wait(5)
        applied.append(len(deliveries))
        return BatchResult()

    monkeypatch.setattr(connection_module, "process_batch", process)
    conn, client = _start()
    _connect(client)
    client.deliver("spBv1.0/g/DDATA/n/d", b"{}", 1)
    client.deliver("spBv1.0/g/DDATA/n/d", b"{}", 2)
    time.sleep(0.2)

    threading.Timer(0.1, gate.set).start()
    conn.stop(timeout=5)

    assert sum(applied) == 2
    assert sorted(client.acks) == [(1, 1), (2, 1)]
    assert client.disconnected and not client.looping and conn.ended


def test_a_broker_that_resolves_to_a_private_address_is_dropped_after_connecting(
    stop_later,
) -> None:
    conn, client = _start(peer="10.0.4.7")
    stop_later(conn)

    _connect(client)

    state, error, _ = conn.snapshot()
    assert state == "error" and "not permitted" in (error or "")
    assert client.disconnected and conn.ended


def test_a_refused_connection_is_reported_with_the_brokers_reason(stop_later) -> None:
    conn, client = _start()
    stop_later(conn)

    client.on_connect(
        client,
        None,
        None,
        SimpleNamespace(is_failure=True, __str__=lambda s: "Not authorized"),
        None,
    )

    state, error, _ = conn.snapshot()
    assert state == "error" and error and "refused" in error


def test_a_lost_connection_is_reported_as_disconnected_while_paho_reconnects(stop_later) -> None:
    conn, client = _start()
    stop_later(conn)
    _connect(client)

    client.on_disconnect(client, None, None, SimpleNamespace(is_failure=True), None)

    assert conn.snapshot()[0] == "disconnected"
    assert client.looping, "the network loop must keep running so paho reconnects"


def test_qos_zero_messages_have_nothing_to_acknowledge(monkeypatch, stop_later) -> None:
    monkeypatch.setattr(connection_module, "process_batch", lambda *_: BatchResult())
    conn, client = _start()
    stop_later(conn)
    _connect(client)

    client.deliver("spBv1.0/g/DDATA/n/d", b"{}", 0, qos=0)
    time.sleep(0.3)

    assert client.acks == []


def test_a_batch_over_its_ceiling_is_held_unacknowledged_and_the_reason_is_exposed(
    monkeypatch, stop_later
) -> None:
    from backend.modules.machine_intake.limits import Admission

    verdicts = [
        Admission(False, "Throttled: this source exceeded 10 messages per minute.", 5),
        Admission(True),
    ]
    processed: list[int] = []
    monkeypatch.setattr(connection_module, "admit", lambda *_a, **_k: verdicts.pop(0))
    monkeypatch.setattr(
        connection_module,
        "process_batch",
        lambda _f, _c, deliveries: processed.append(len(deliveries)) or BatchResult(),
    )
    seen: list[str | None] = []
    conn, client = _start()
    stop_later(conn)
    conn._sleep = lambda seconds: seen.append(conn.snapshot()[1]) or None
    _connect(client)

    client.deliver("spBv1.0/g/DDATA/n/d", b"{}", 1)
    _wait(lambda: client.acks == [(1, 1)])

    assert seen == ["Throttled: this source exceeded 10 messages per minute."]
    assert processed == [1]
    assert conn.snapshot()[1] is None
