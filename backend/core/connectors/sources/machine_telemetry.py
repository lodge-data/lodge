"""Machine telemetry: live plant data from a gateway push or an MQTT broker.

Plant gateways push Sparkplug and MES messages to ``/api/machine-intake/ingest``
with this connector's gateway token, or Lodge's intake worker subscribes to the
plant broker. Either way every message is kept verbatim in the raw ledger first.
Each live pipeline window this source reads the accepted messages after its
cursor and appends one typed row per reading to one DataTable per stream. The
pipeline's transforms and mapping step take it from there.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Callable
from typing import Any, ClassVar, Optional

from backend.core.connectors.sources.base import (
    Source,
    StateMode,
    Stream,
    StreamRecord,
    SyncMode,
)
from backend.core.connectors.sources.errors import ConnectorError, ConnectorErrorKind
from backend.core.connectors.sources.registry import SourceRegistry
from backend.core.connectors.sources.spec import SECRET_MARKER, ConfigSpec
from backend.modules.machine_intake.sources import (
    CONNECTOR_TYPE,
    TelemetryConfig,
    telemetry_config,
)

logger = logging.getLogger(__name__)

_STREAM_NAME = "messages"


@SourceRegistry.register
class MachineTelemetrySource(Source):
    """A plant gateway or broker feeding one project."""

    connector_type: ClassVar[str] = CONNECTOR_TYPE
    OUTPUT_KINDS = ("tables",)
    DEFAULT_ENTITY_MODEL = "time_series"

    def __init__(self, credentials: dict[str, Any], config: dict[str, Any]) -> None:
        super().__init__(credentials, config)
        self._config: TelemetryConfig = telemetry_config(
            config, has_password=bool(credentials.get("password"))
        )
        self._mapping = self._config.intake_mapping()
        self._session_factory: Callable[[], Any] | None = None
        self._connector: Any | None = None
        self._progress_reporter: Callable[[dict[str, Any]], None] | None = None
        self._window: dict[str, Any] = {}

    @classmethod
    def predict_table_names(cls, config: dict[str, Any]) -> Optional[list[str]]:
        try:
            mapping = telemetry_config(config).intake_mapping()
        except ValueError:
            return None
        return [f"{stream.display_name} readings" for stream in mapping.streams]

    def bind_runtime(self, *, session_factory: Callable[[], Any], connector: Any) -> None:
        self._session_factory = session_factory
        self._connector = connector

    def set_progress_reporter(self, reporter: Optional[Callable[[dict[str, Any]], None]]) -> None:
        self._progress_reporter = reporter

    def check_connection(self) -> tuple[bool, Optional[str]]:
        mqtt = self._config.mqtt
        if mqtt is None:
            return True, None
        from backend.modules.machine_intake.broker_policy import (
            BrokerNotAllowed,
            assert_broker_host_allowed,
        )

        try:
            assert_broker_host_allowed(mqtt.host)
        except BrokerNotAllowed as exc:
            return False, str(exc)
        return True, None

    def streams(self) -> list[Stream]:
        return [MachineTelemetryMessages(source=self)]

    @classmethod
    def has_pending_input(cls, session: Any, connector: Any) -> bool:
        """Whether the ledger holds messages after this connector's cursor."""

        from backend.modules.machine_intake.sources import endpoint_for
        from backend.modules.machine_intake.window import has_unread

        endpoint = endpoint_for(session, connector)
        if endpoint is None:
            # Messages are only ever retained against an endpoint.
            return False
        return has_unread(session, connector_id=connector.id, endpoint_id=endpoint.id)

    def run_window(self) -> dict[str, Any]:
        """Read and append one window; the returned dict is the stream record.

        The window reads and advances its own cursor in the transaction that
        appends its rows. The record carries the new cursor so the framework's
        copy of the stream state agrees with it.
        """

        from backend.modules.machine_intake.sources import ensure_endpoint
        from backend.modules.machine_intake.window import run_window

        if self._session_factory is None or self._connector is None:
            raise RuntimeError("machine telemetry source needs its runtime bound before a sync")
        connector = self._connector
        with self._session_factory() as session:
            from backend.models.connectors.configs import ConnectorConfig

            live = session.get(ConnectorConfig, connector.id)
            if live is None:
                raise RuntimeError("machine telemetry connector no longer exists")
            endpoint = ensure_endpoint(session, live)
            session.commit()
            endpoint_id = endpoint.id
        readings, writes = run_window(
            self._session_factory,
            tenant_id=connector.tenant_id,
            project_id=connector.project_id,
            endpoint_id=endpoint_id,
            connector_id=connector.id,
            connector_name=connector.display_name or "Machine telemetry",
            mapping=self._mapping,
            limit=self._config.max_messages_per_window,
        )
        self._window = {
            "endpoint_id": str(endpoint_id),
            "envelopes": readings.envelopes,
            "rows": readings.row_count(),
            "tables": [
                {
                    "id": str(write.datatable_id),
                    "rows": write.rows,
                    "mode": "append",
                    "display_name": write.display_name,
                    "stream": write.stream,
                }
                for write in writes
            ],
        }
        if self._progress_reporter is not None:
            self._progress_reporter(
                {
                    "phase": "reading_live_messages",
                    "phase_label": "Reading live machine messages",
                    "message": (
                        f"Read {readings.envelopes:,} message(s) into "
                        f"{readings.row_count():,} row(s)"
                    ),
                    "counts": {
                        "messages_read": readings.envelopes,
                        "rows_appended": readings.row_count(),
                    },
                }
            )
        return {
            "status": "processed" if readings.envelopes else "skipped",
            "messages": readings.envelopes,
            "rows": readings.row_count(),
            **({"cursor": readings.cursor.as_state()} if readings.cursor else {}),
        }

    def finalize_sync(
        self,
        *,
        session_factory: Any,
        connector: Any,
        processed_document_ids: list[Any],
    ) -> dict[str, Any]:
        del processed_document_ids
        from backend.models.connectors.configs import ConnectorConfig
        from backend.modules.machine_intake.sources import endpoint_for, health_summary

        with session_factory() as session:
            live = session.get(ConnectorConfig, connector.id)
            endpoint = endpoint_for(session, live) if live is not None else None
            health = (
                health_summary(endpoint, transport=self._config.transport)
                if endpoint is not None
                else None
            )
        return {
            CONNECTOR_TYPE: {
                "tables": list(self._window.get("tables") or []),
                "window": {
                    "messages_read": int(self._window.get("envelopes") or 0),
                    "rows_appended": int(self._window.get("rows") or 0),
                },
                "health": health,
            }
        }

    @classmethod
    def spec(cls) -> ConfigSpec:
        return ConfigSpec(
            connector_type=cls.connector_type,
            display_name="Machine telemetry",
            documentation_url="https://docs.lodgelabs.ai/machine-telemetry-intake",
            config_schema={
                "type": "object",
                "properties": {
                    "transport": {
                        "type": "string",
                        "enum": ["https_push", "mqtt"],
                        "default": "https_push",
                        "title": "How data arrives",
                        "description": (
                            "https_push: a plant gateway posts messages to Lodge with this "
                            "connector's gateway token. mqtt: Lodge subscribes to the plant "
                            "broker."
                        ),
                    },
                    "mqtt": {
                        "type": "object",
                        "title": "Plant broker",
                        "description": "Only for the mqtt transport.",
                        "properties": {
                            "host": {"type": "string", "title": "Host"},
                            "port": {"type": "integer", "default": 1883, "title": "Port"},
                            "tls": {"type": "boolean", "default": False, "title": "Use TLS"},
                            "username": {"type": "string", "title": "Username"},
                            "client_id": {"type": "string", "title": "Client id"},
                            "topic_filters": {
                                "type": "array",
                                "items": {"type": "string"},
                                "title": "Extra topic filters",
                            },
                        },
                    },
                    "mapping": {
                        "type": "object",
                        "title": "Stream mapping",
                        "description": (
                            "Which messages become rows of which stream table: selectors "
                            "(Sparkplug message types or MQTT topic and event types), the "
                            "identity of the thing each row is about, and one typed column "
                            "per field. Omit to start from the default machine-cell profile "
                            "(GET /api/machine-intake/default-mapping)."
                        ),
                    },
                    "max_messages_per_window": {
                        "type": "integer",
                        "default": 5000,
                        "minimum": 1,
                        "maximum": 50000,
                        "title": "Messages per live window",
                        "description": "Upper bound on messages read into tables per window.",
                    },
                },
            },
            credentials_schema={
                "type": "object",
                "properties": {
                    "password": {
                        "type": "string",
                        "format": "password",
                        "title": "Broker password",
                        "description": "Only for the mqtt transport.",
                        SECRET_MARKER: True,
                    }
                },
            },
            features={
                "supports_check_connection": True,
                "supports_incremental": True,
                "supports_streaming": True,
                "default_state_mode": "internal",
                "trigger_modes": ["stream", "manual"],
                "default_sync_interval_minutes": None,
                "minimum_sync_interval_minutes": None,
                "stream_transport": "push",
                "root_pipeline": "live_mapped",
                "rate_limit_notes": (
                    "Messages are retained on arrival; a stopped pipeline loses nothing "
                    "and catches up from the ledger when it runs again."
                ),
            },
            handler_categories=[],
        )

    @staticmethod
    def categorize_error(exc: BaseException) -> ConnectorError:
        if isinstance(exc, ValueError):
            return ConnectorError.from_kind(ConnectorErrorKind.CONFIG_INVALID, message=str(exc))
        return ConnectorError.from_kind(ConnectorErrorKind.UNKNOWN, message=str(exc)[:500])


class MachineTelemetryMessages(Stream):
    """Accepted ledger messages after the cursor, one window per read."""

    state_mode: ClassVar[StateMode] = "internal"
    emit_documents: ClassVar[bool] = False

    def __init__(self, *, source: MachineTelemetrySource) -> None:
        self._source = source
        self.name = _STREAM_NAME  # type: ignore[misc]
        self.primary_key = "envelope_id"  # type: ignore[misc]
        self.cursor_field = "received_at"  # type: ignore[misc]

    async def read_records(
        self,
        sync_mode: SyncMode,
        stream_state: Optional[dict[str, Any]] = None,
    ) -> AsyncIterator[StreamRecord]:
        del sync_mode, stream_state
        record = await asyncio.to_thread(self._source.run_window)
        if record["messages"]:
            yield StreamRecord(data=record, file_info=None)

    def get_updated_state(
        self,
        current_stream_state: Optional[dict[str, Any]],
        latest_record_data: dict[str, Any],
    ) -> dict[str, Any]:
        cursor = latest_record_data.get("cursor")
        return dict(cursor) if isinstance(cursor, dict) else dict(current_stream_state or {})


__all__ = ["MachineTelemetryMessages", "MachineTelemetrySource"]
