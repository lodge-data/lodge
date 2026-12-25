"""The supervisor keeps one broker connection per MQTT machine telemetry connector."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from sqlmodel import Session

from backend.models.connectors.configs import ConnectorConfig
from backend.models.connectors.machine_intake import MachineIntakeSource
from backend.models.projects.projects import Project
from backend.modules.machine_intake import broker_policy
from backend.modules.machine_intake import supervisor as supervisor_module
from backend.modules.machine_intake.supervisor import Supervisor
from backend.tests.integration.pipelines.machine_intake_helpers import make_connector
from backend.tests.support.fake_mqtt import FakeClient

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("native_scratch_for_small_tests")]


class FakeLockConnection:
    """Postgres session advisory locks: one holder per key across all workers."""

    def __init__(self, held: dict[str, "FakeLockConnection"]) -> None:
        self._held = held
        self.closed = False

    def execute(self, statement, params):
        key = params["key"]
        if "pg_try_advisory_lock" in str(statement):
            holder = self._held.setdefault(key, self)
            return SimpleNamespace(scalar=lambda: holder is self)
        if self._held.get(key) is self:
            del self._held[key]
        return SimpleNamespace(scalar=lambda: None)

    def close(self) -> None:
        self.closed = True
        for key in [k for k, v in self._held.items() if v is self]:
            del self._held[key]


@pytest.fixture
def cluster(monkeypatch, session_factory):
    """Two workers' worth of wiring: shared locks, the test session, fake brokers."""

    held: dict[str, FakeLockConnection] = {}
    monkeypatch.setattr(supervisor_module, "Session", lambda _engine: session_factory())
    monkeypatch.setattr(broker_policy, "resolve_is_public", lambda host: True)

    def worker() -> tuple[Supervisor, list[FakeClient]]:
        clients: list[FakeClient] = []

        def factory(_client_id: str) -> FakeClient:
            clients.append(FakeClient())
            return clients[-1]

        supervisor = Supervisor(
            object(),  # type: ignore[arg-type]
            client_factory=factory,
            flush_seconds=0.05,
            flush_messages=10,
        )
        locks = FakeLockConnection(held)
        supervisor._locks = locks  # type: ignore[assignment]
        supervisor._lock_connection = lambda: locks  # type: ignore[method-assign]
        return supervisor, clients

    return SimpleNamespace(worker=worker, held=held)


def _mqtt_source(
    db_session: Session, project: Project, name: str = "gateway"
) -> tuple[ConnectorConfig, MachineIntakeSource]:
    connector, endpoint, _ctx, _token = make_connector(
        db_session,
        project,
        name,
        config={"transport": "mqtt", "mqtt": {"host": "broker.example.com", "tls": True}},
        credentials={"password": "pw"},
    )
    return connector, endpoint


def test_an_active_broker_source_gets_one_connection_and_reports_its_state(
    db_session: Session, project: Project, cluster
) -> None:
    _connector, source = _mqtt_source(db_session, project)
    make_connector(db_session, project, "http only")  # no broker: nothing to connect
    supervisor, clients = cluster.worker()

    supervisor.reconcile()
    supervisor.reconcile()

    assert len(clients) == 1 and clients[0].looping
    clients[0].on_connect(clients[0], None, None, SimpleNamespace(is_failure=False), None)
    supervisor.heartbeat()
    db_session.refresh(source)
    assert source.connection_state == "connected"
    assert source.worker_heartbeat_at is not None and source.last_connected_at is not None
    supervisor.shutdown()
    db_session.refresh(source)
    assert source.connection_state == "disconnected" and clients[0].disconnected


def test_two_workers_never_hold_the_same_source(
    db_session: Session, project: Project, cluster
) -> None:
    _mqtt_source(db_session, project)
    first, first_clients = cluster.worker()
    second, second_clients = cluster.worker()

    first.reconcile()
    second.reconcile()

    assert len(first_clients) == 1 and second_clients == []
    first.shutdown()
    second.reconcile()
    assert len(second_clients) == 1, "the surviving worker takes over once the lock is free"
    second.shutdown()


def test_disconnecting_the_connector_drops_its_connection(
    db_session: Session, project: Project, cluster
) -> None:
    connector, source = _mqtt_source(db_session, project)
    supervisor, clients = cluster.worker()
    supervisor.reconcile()

    connector.status = "disconnected"
    db_session.add(connector)
    db_session.commit()
    supervisor.reconcile()

    assert clients[0].disconnected
    db_session.refresh(source)
    assert source.connection_state == "disconnected"
    supervisor.reconcile()
    assert len(clients) == 1, "a disconnected connector is not reconnected"


def test_changing_the_mapping_reconnects_with_the_new_subscriptions(
    db_session: Session, project: Project, cluster
) -> None:
    connector, _source = _mqtt_source(db_session, project)
    supervisor, clients = cluster.worker()
    supervisor.reconcile()

    from backend.modules.machine_intake.profiles import machine_cell_profile

    mapping = machine_cell_profile()
    mapping["allowed_groups"] = ["plant-a"]
    connector.config_json = {**dict(connector.config_json or {}), "mapping": mapping}
    db_session.add(connector)
    db_session.commit()
    supervisor.reconcile()

    assert len(clients) == 2 and clients[0].disconnected and not clients[1].disconnected
    clients[1].on_connect(clients[1], None, None, SimpleNamespace(is_failure=False), None)
    assert ("spBv1.0/plant-a/#", 1) in clients[1].subscribed
    supervisor.shutdown()


def test_a_broker_that_is_no_longer_allowed_is_reported_instead_of_connected(
    db_session: Session, project: Project, cluster, monkeypatch
) -> None:
    _connector, source = _mqtt_source(db_session, project)
    monkeypatch.setattr(broker_policy, "resolve_is_public", lambda host: False)
    supervisor, clients = cluster.worker()

    supervisor.reconcile()

    assert clients == []
    db_session.refresh(source)
    assert source.connection_state == "error"
    assert source.last_error and "PRIVATE_BROKER_HOSTS" in source.last_error


def test_a_source_blocked_by_project_policy_is_not_connected(
    db_session: Session, project: Project, cluster, monkeypatch
) -> None:
    from backend.modules.machine_intake.sources import IngestionBlocked

    _connector, source = _mqtt_source(db_session, project)

    def blocked(_session, _row):
        raise IngestionBlocked("Project policy blocks ingestion: export controls")

    monkeypatch.setattr(supervisor_module, "ensure_ingestion_allowed", blocked)
    supervisor, clients = cluster.worker()

    supervisor.reconcile()

    assert clients == []
    db_session.refresh(source)
    assert "export controls" in (source.last_error or "")


def test_one_unreadable_source_does_not_stop_the_others_connecting(
    db_session: Session, project: Project, cluster
) -> None:
    broken_connector, broken = _mqtt_source(db_session, project, "broken")
    _healthy_connector, healthy = _mqtt_source(db_session, project, "healthy")
    broken_connector.config_json = {"transport": "mqtt", "mqtt": {"host": "b", "port": "x"}}
    db_session.add(broken_connector)
    db_session.commit()
    supervisor, clients = cluster.worker()

    supervisor.reconcile()

    assert len(clients) == 1
    db_session.refresh(broken)
    db_session.refresh(healthy)
    assert broken.connection_state == "error" and broken.last_error
    assert healthy.last_error is None
    supervisor.shutdown()
