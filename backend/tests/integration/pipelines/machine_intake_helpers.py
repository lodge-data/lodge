"""Shared fixtures for machine telemetry integration tests."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from sqlmodel import Session

from backend.core.connectors.security.crypto import encrypt_credentials
from backend.models.connectors.configs import ConnectorConfig
from backend.models.connectors.machine_intake import MachineIntakeSource
from backend.models.connectors.stream_states import ConnectorStreamState
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.machine_intake.decode import Delivery
from backend.modules.machine_intake.sources import (
    CONNECTOR_TYPE,
    SourceContext,
    ensure_endpoint,
    rotate_token,
)
from backend.modules.machine_intake.window import CURSOR_STREAM, run_window, stream_tables
from backend.modules.managed_pipelines.apply_mapping_runtime import apply_tables
from backend.tests.support.pipeline_actors import as_pipeline_worker

STREAM = Path(__file__).resolve().parents[2] / "fixtures/machine_intake/machining_cell_stream.jsonl"


def recorded_stream() -> list[dict]:
    """The twin's published messages as ``{"topic", "t", "payload"}`` lines."""

    return [json.loads(line) for line in STREAM.read_text(encoding="utf-8").splitlines() if line]


def delivery(record: dict, transport: str = "mqtt") -> Delivery:
    return Delivery(
        topic=record["topic"],
        payload=json.dumps(record["payload"], separators=(",", ":")).encode(),
        transport=transport,  # type: ignore[arg-type]
        received_at=datetime.now(timezone.utc),
    )


def deliveries(records: Iterable[dict], transport: str = "mqtt") -> list[Delivery]:
    return [delivery(record, transport) for record in records]


def make_connector(
    session: Session,
    project: Project,
    name: str = "Cell 1 gateway",
    config: dict[str, Any] | None = None,
    credentials: dict[str, Any] | None = None,
) -> tuple[ConnectorConfig, MachineIntakeSource, SourceContext, str]:
    """A machine telemetry connector, its receive endpoint, and a gateway token."""

    connector = ConnectorConfig(
        project_id=project.id,
        tenant_id=project.tenant_id,
        connector_type=CONNECTOR_TYPE,
        display_name=name,
        credentials_encrypted=encrypt_credentials(dict(credentials or {})),
        config_json=dict(config or {}),
        status="active",
    )
    session.add(connector)
    session.flush()
    endpoint = ensure_endpoint(session, connector)
    token = rotate_token(endpoint)
    session.add(endpoint)
    session.commit()
    return connector, endpoint, SourceContext.of(endpoint, connector), token


class LiveWindows:
    """What a connector's live pipeline does each window, without the scheduler:
    read the ledger into stream tables, then map every stream table's new rows."""

    def __init__(self, session_factory, ctx: SourceContext, *, limit: int = 50_000) -> None:
        self._session_factory = session_factory
        self._ctx = ctx
        self._limit = limit

    def run(self, *, actor_id: uuid.UUID | None = None) -> int:
        envelopes = self.read()
        with self._session_factory() as session:
            project = session.get(Project, self._ctx.project_id)
            assert project is not None
            # Mapping writes records and their lineage as the system worker.
            as_pipeline_worker(apply_tables)(
                session,
                project=project,
                tables=list(self.tables(session).values()),
                actor_id=actor_id,
            )
            session.commit()
        return envelopes

    def read(self) -> int:
        """The source step alone: read the ledger into the stream tables."""

        readings, _writes = run_window(
            self._session_factory,
            tenant_id=self._ctx.tenant_id,
            project_id=self._ctx.project_id,
            endpoint_id=self._ctx.id,
            connector_id=self._ctx.connector_id,
            connector_name=self._ctx.name,
            mapping=self._ctx.mapping,
            limit=self._limit,
        )
        return readings.envelopes

    def reset_cursor(self) -> None:
        """Clear the connector's cursor, as an operator does to re-read the ledger."""

        with self._session_factory() as session:
            state = session.get(ConnectorStreamState, (self._ctx.connector_id, CURSOR_STREAM))
            if state is not None:
                session.delete(state)
                session.commit()

    def tables(self, session: Session) -> dict[str, DataTable]:
        return stream_tables(
            session,
            project_id=self._ctx.project_id,
            connector_id=self._ctx.connector_id,
            streams=[stream.name for stream in self._ctx.mapping.streams],
        )
