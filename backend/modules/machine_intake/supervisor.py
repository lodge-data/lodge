"""Keeps one broker connection per MQTT machine telemetry connector, across restarts.

The supervisor reads the connector table on a short interval, so creating,
disconnecting, editing or removing a broker connection takes effect without
restarting the worker. Connections are keyed by the connector's receive
endpoint, whose counters and connection state the ingest path shares. Two workers never hold the
same source: each connection is guarded by a
Postgres session advisory lock, which the lock connection loses if the worker or
its database link dies, and the supervisor then drops every connection it held
rather than risk two subscribers with one client id fighting over a session.
"""

from __future__ import annotations

import hashlib
import json
import logging
import threading
import uuid
from datetime import datetime, timezone
from typing import Any, Callable

from sqlalchemy import Engine, text, update
from sqlalchemy.engine import Connection
from sqlmodel import Session, col, select

from backend.core.middleware.tenant_context import tenant_scope
from backend.models.connectors.configs import ConnectorConfig
from backend.models.connectors.machine_intake import MachineIntakeSource
from backend.modules.machine_intake import metrics
from backend.modules.machine_intake.broker_policy import (
    assert_broker_host_allowed,
)
from backend.modules.machine_intake.connection import SourceConnection
from backend.modules.machine_intake.sources import (
    CONNECTOR_TYPE,
    IngestionBlocked,
    SourceContext,
    ensure_endpoint,
    ensure_ingestion_allowed,
    mqtt_password,
    telemetry_config,
)

logger = logging.getLogger(__name__)
TICK_SECONDS = 1.0


class _OwnedConnection:
    def __init__(self, connection: SourceConnection, fingerprint: str, tenant_id: uuid.UUID | None):
        self.connection = connection
        self.fingerprint = fingerprint
        self.tenant_id = tenant_id
        self.reported_connected_at: datetime | None = None
        self.reported_error: str | None = None


class Supervisor:
    def __init__(
        self,
        engine: Engine,
        *,
        client_factory: Callable[[str], Any],
        flush_seconds: float,
        flush_messages: int,
        refresh_seconds: float = 15.0,
        heartbeat_seconds: float = 5.0,
    ) -> None:
        self._engine = engine
        self._client_factory = client_factory
        self._flush_seconds = flush_seconds
        self._flush_messages = flush_messages
        self._refresh_seconds = refresh_seconds
        self._heartbeat_seconds = heartbeat_seconds
        self._owned: dict[uuid.UUID, _OwnedConnection] = {}
        self._locks: Connection | None = None

    # -- loop ------------------------------------------------------------

    def run(self, stop: threading.Event) -> None:
        next_refresh = next_heartbeat = 0.0
        clock = 0.0
        while not stop.is_set():
            try:
                if clock >= next_refresh:
                    self.reconcile()
                    next_refresh = clock + self._refresh_seconds
                if clock >= next_heartbeat:
                    self.heartbeat()
                    next_heartbeat = clock + self._heartbeat_seconds
            except Exception:
                logger.exception("machine intake supervisor tick failed")
            stop.wait(TICK_SECONDS)
            clock += TICK_SECONDS
        self.shutdown()

    def shutdown(self) -> None:
        for source_id in list(self._owned):
            self._release(source_id, final_state="disconnected")
        if self._locks is not None:
            self._locks.close()
            self._locks = None

    # -- reconciliation --------------------------------------------------

    def reconcile(self) -> None:
        with Session(self._engine) as session:
            connectors = session.exec(
                select(ConnectorConfig)
                .where(col(ConnectorConfig.connector_type) == CONNECTOR_TYPE)
                .where(ConnectorConfig.config_json["transport"].astext == "mqtt")  # type: ignore[index]
            ).all()
            wanted: dict[uuid.UUID, tuple[str, ConnectorConfig, MachineIntakeSource]] = {}
            for connector in connectors:
                try:
                    with tenant_scope(connector.tenant_id):
                        endpoint = ensure_endpoint(session, connector)
                        session.commit()
                    if self._allowed(session, connector, endpoint):
                        wanted[endpoint.id] = (_fingerprint(connector), connector, endpoint)
                except Exception as exc:
                    # One unreadable connector must not stop the others from connecting.
                    session.rollback()
                    logger.exception(
                        "machine telemetry connector %s could not be evaluated", connector.id
                    )
                    endpoint_row = session.exec(
                        select(MachineIntakeSource).where(
                            col(MachineIntakeSource.connector_config_id) == connector.id
                        )
                    ).first()
                    if endpoint_row is not None:
                        self._record_error(
                            endpoint_row.id, connector.tenant_id, f"{type(exc).__name__}: {exc}"
                        )
            for source_id, owned in list(self._owned.items()):
                current = wanted.get(source_id)
                if current is None or current[0] != owned.fingerprint or owned.connection.ended:
                    self._release(source_id, final_state="disconnected")
            for source_id, (fingerprint, connector, endpoint) in wanted.items():
                if source_id not in self._owned:
                    self._acquire(connector, endpoint, fingerprint)
        self._publish_gauges()

    def _allowed(
        self, session: Session, connector: ConnectorConfig, endpoint: MachineIntakeSource
    ) -> bool:
        try:
            with tenant_scope(connector.tenant_id):
                ensure_ingestion_allowed(session, connector)
            return True
        except IngestionBlocked as exc:
            self._record_error(endpoint.id, connector.tenant_id, str(exc))
            return False

    def _acquire(
        self, connector: ConnectorConfig, endpoint: MachineIntakeSource, fingerprint: str
    ) -> None:
        try:
            config = telemetry_config(connector.config_json)
            assert config.mqtt is not None
            settings = config.mqtt
            assert_broker_host_allowed(settings.host)
        except ValueError as exc:
            self._record_error(endpoint.id, connector.tenant_id, str(exc))
            return
        if not self._try_lock(endpoint.id):
            return
        try:
            with tenant_scope(connector.tenant_id), Session(self._engine) as session:
                password = mqtt_password(session, connector)
            ctx = SourceContext.of(endpoint, connector)
            connection = SourceConnection(
                ctx,
                settings,
                password,
                session_factory=lambda: Session(self._engine),
                client_factory=self._client_factory,
                flush_seconds=self._flush_seconds,
                flush_messages=self._flush_messages,
            )
            connection.start()
        except Exception as exc:
            self._unlock(endpoint.id)
            logger.exception("machine telemetry connector %s could not start", connector.id)
            self._record_error(
                endpoint.id, connector.tenant_id, f"Could not start: {type(exc).__name__}: {exc}"
            )
            return
        self._owned[endpoint.id] = _OwnedConnection(connection, fingerprint, connector.tenant_id)

    def _release(self, source_id: uuid.UUID, *, final_state: str) -> None:
        owned = self._owned.pop(source_id, None)
        if owned is None:
            return
        try:
            owned.connection.stop()
        except Exception:
            logger.exception("machine intake source %s did not stop cleanly", source_id)
        self._unlock(source_id)
        self._write_state(source_id, owned.tenant_id, state=final_state)

    # -- advisory locks --------------------------------------------------

    def _lock_connection(self) -> Connection:
        if self._locks is None:
            self._locks = self._engine.connect().execution_options(isolation_level="AUTOCOMMIT")
        return self._locks

    def _try_lock(self, source_id: uuid.UUID) -> bool:
        try:
            return bool(
                self._lock_connection()
                .execute(
                    text("SELECT pg_try_advisory_lock(hashtextextended(:key, 0))"),
                    {"key": f"machine-intake-connection:{source_id}"},
                )
                .scalar()
            )
        except Exception:
            self._drop_everything("lock connection lost")
            return False

    def _unlock(self, source_id: uuid.UUID) -> None:
        if self._locks is None:
            return
        try:
            self._locks.execute(
                text("SELECT pg_advisory_unlock(hashtextextended(:key, 0))"),
                {"key": f"machine-intake-connection:{source_id}"},
            )
        except Exception:
            self._drop_everything("lock connection lost")

    def _drop_everything(self, reason: str) -> None:
        logger.error("machine intake supervisor: %s; releasing all connections", reason)
        for source_id in list(self._owned):
            owned = self._owned.pop(source_id)
            owned.connection.stop()
        if self._locks is not None:
            try:
                self._locks.close()
            finally:
                self._locks = None

    # -- health ----------------------------------------------------------

    def heartbeat(self) -> None:
        for source_id, owned in list(self._owned.items()):
            state, error, connected_at = owned.connection.snapshot()
            values: dict[str, Any] = {}
            if connected_at is not None and connected_at != owned.reported_connected_at:
                values["last_connected_at"] = connected_at
                owned.reported_connected_at = connected_at
            if error is not None and error != owned.reported_error:
                values.update(last_error=error, last_error_at=datetime.now(timezone.utc))
            owned.reported_error = error
            self._write_state(source_id, owned.tenant_id, state=state, **values)
        self._publish_gauges()

    def _write_state(
        self, source_id: uuid.UUID, tenant_id: uuid.UUID | None, *, state: str, **values: Any
    ) -> None:
        try:
            with tenant_scope(tenant_id), Session(self._engine) as session:
                session.execute(
                    update(MachineIntakeSource)
                    .where(col(MachineIntakeSource.id) == source_id)
                    .values(
                        connection_state=state,
                        worker_heartbeat_at=datetime.now(timezone.utc),
                        **values,
                    )
                )
                session.commit()
        except Exception:
            logger.exception("machine intake source %s state could not be recorded", source_id)

    def _record_error(
        self, source_id: uuid.UUID, tenant_id: uuid.UUID | None, message: str
    ) -> None:
        self._write_state(
            source_id,
            tenant_id,
            state="error",
            last_error=message,
            last_error_at=datetime.now(timezone.utc),
        )

    def _publish_gauges(self) -> None:
        counts: dict[str, int] = {}
        for owned in self._owned.values():
            state = owned.connection.snapshot()[0]
            counts[state] = counts.get(state, 0) + 1
        for state in ("connecting", "connected", "disconnected", "error"):
            metrics.CONNECTIONS.labels(state=state).set(counts.get(state, 0))
        metrics.QUEUE_DEPTH.set(sum(owned.connection.depth for owned in self._owned.values()))


def _fingerprint(connector: ConnectorConfig) -> str:
    material = json.dumps(
        [connector.config_json, connector.credentials_encrypted, connector.status],
        sort_keys=True,
        default=str,
    )
    return hashlib.sha256(material.encode()).hexdigest()


__all__ = ["Supervisor"]
