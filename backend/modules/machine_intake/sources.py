"""Machine telemetry connector configuration, receive endpoints and gateway tokens.

A ``machine_telemetry`` connector is configured like any other connector: its
``config_json`` holds the transport, broker settings and stream mapping, and its
credentials hold the broker password. Each connector has one receive endpoint
(``MachineIntakeSource``) that holds the gateway token hash, the broker
connection state and the message counters, because those change at message
rate and are read by the ingest path before any connector code runs.
"""

from __future__ import annotations

import hmac
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlmodel import Session, col, select

from backend.core.policies.project_policy import (
    ProjectPolicyError,
    ProjectPolicyOperation,
    enforce_project_policy,
)
from backend.core.security.tokens import generate_plaintext, hash_token
from backend.models.base import utcnow
from backend.models.connectors.configs import ConnectorConfig
from backend.models.connectors.machine_intake import MachineIntakeSource
from backend.models.projects.projects import Project
from backend.modules.machine_intake.broker_policy import (
    BrokerNotAllowed,
    allowed_private_hosts,
    normalize_host,
)
from backend.modules.machine_intake.config import IntakeMapping, parse_mapping
from backend.modules.machine_intake.limits import THROTTLED_PREFIX
from backend.modules.machine_intake.profiles import machine_cell_profile
from backend.modules.machine_intake.topics import valid_filter

CONNECTOR_TYPE = "machine_telemetry"
TOKEN_PREFIX = "mti_"
_TOKEN_BYTES = 24
_CLIENT_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
#: A worker that has not heartbeated this recently is not holding the connection.
WORKER_STALE_AFTER = timedelta(seconds=90)
#: A connected source with no message this long is reported as quiet.
QUIET_AFTER = timedelta(minutes=10)


class MqttSettings(BaseModel):
    """Where the intake worker connects to read a plant broker."""

    model_config = ConfigDict(extra="forbid")

    host: str = Field(min_length=1, max_length=253)
    port: int = Field(default=1883, ge=1, le=65535)
    tls: bool = False
    username: str | None = Field(default=None, max_length=256)
    client_id: str | None = None
    # Added to the filters the mapping implies, e.g. a vendor namespace.
    topic_filters: list[str] = Field(default_factory=list, max_length=32)

    @field_validator("host")
    @classmethod
    def _host(cls, value: str) -> str:
        try:
            return normalize_host(value)
        except BrokerNotAllowed as exc:
            raise ValueError(str(exc)) from None

    @field_validator("client_id")
    @classmethod
    def _client_id(cls, value: str | None) -> str | None:
        if value is not None and not _CLIENT_ID.fullmatch(value):
            raise ValueError("client_id may use letters, digits, '.', '_' and '-' (64 max)")
        return value

    @field_validator("topic_filters")
    @classmethod
    def _filters(cls, values: list[str]) -> list[str]:
        bad = [value for value in values if not valid_filter(value)]
        if bad:
            raise ValueError(f"invalid MQTT topic filters: {bad}")
        return values


class TelemetryConfig(BaseModel):
    """A machine telemetry connector's ``config_json``, validated."""

    model_config = ConfigDict(extra="forbid")

    transport: Literal["https_push", "mqtt"] = "https_push"
    mqtt: MqttSettings | None = None
    # Omitted: the default machine-tool and MES profile.
    mapping: dict[str, Any] | None = None
    max_messages_per_window: int = Field(default=5_000, ge=1, le=50_000)

    @model_validator(mode="after")
    def _check(self) -> TelemetryConfig:
        if self.transport == "mqtt" and self.mqtt is None:
            raise ValueError("an mqtt transport needs broker settings in mqtt")
        if self.transport == "https_push" and self.mqtt is not None:
            raise ValueError("mqtt broker settings apply only to the mqtt transport")
        return self

    def intake_mapping(self) -> IntakeMapping:
        return parse_mapping(self.mapping if self.mapping is not None else machine_cell_profile())


def telemetry_config(raw: dict[str, Any] | None, *, has_password: bool = False) -> TelemetryConfig:
    """Parse and check a connector's config. Raises ``ValueError`` naming the problem."""

    config = TelemetryConfig.model_validate(dict(raw or {}))
    config.intake_mapping()
    mqtt = config.mqtt
    if mqtt is not None:
        has_credentials = bool(mqtt.username or has_password)
        if has_credentials and not mqtt.tls and mqtt.host not in allowed_private_hosts():
            raise ValueError(
                "broker credentials would cross the network in plaintext: enable tls, or have "
                "the operator list this broker in LODGE_MACHINE_INTAKE_PRIVATE_BROKER_HOSTS"
            )
    return config


@dataclass(frozen=True)
class SourceContext:
    """Everything batch processing needs, detached from any session.

    ``id`` is the receive endpoint; ``connector_id`` the connector that owns it.
    """

    id: uuid.UUID
    connector_id: uuid.UUID
    tenant_id: uuid.UUID | None
    project_id: uuid.UUID
    name: str
    mapping: IntakeMapping

    @classmethod
    def of(cls, endpoint: MachineIntakeSource, connector: ConnectorConfig) -> SourceContext:
        return cls(
            id=endpoint.id,
            connector_id=connector.id,
            tenant_id=endpoint.tenant_id,
            project_id=endpoint.project_id,
            name=connector.display_name or "Machine telemetry",
            mapping=telemetry_config(connector.config_json).intake_mapping(),
        )


def issue_token() -> tuple[str, str, str]:
    """``(plaintext, sha256 hash, display prefix)``. The plaintext is shown once."""

    plaintext = generate_plaintext(prefix=TOKEN_PREFIX, random_bytes=_TOKEN_BYTES)
    return plaintext, hash_token(plaintext), plaintext[: len(TOKEN_PREFIX) + 6]


def endpoint_for(session: Session, connector: ConnectorConfig) -> MachineIntakeSource | None:
    return session.exec(
        select(MachineIntakeSource).where(
            col(MachineIntakeSource.connector_config_id) == connector.id
        )
    ).first()


def ensure_endpoint(session: Session, connector: ConnectorConfig) -> MachineIntakeSource:
    """The connector's receive endpoint, created on first use.

    A new endpoint gets a token nobody has seen; ``rotate_token`` issues one a
    gateway can use.
    """

    if connector.connector_type != CONNECTOR_TYPE:
        raise ValueError("only a machine telemetry connector has a receive endpoint")
    existing = endpoint_for(session, connector)
    if existing is not None:
        return existing
    _plaintext, token_hash, prefix = issue_token()
    endpoint = MachineIntakeSource(
        tenant_id=connector.tenant_id,
        project_id=connector.project_id,
        connector_config_id=connector.id,
        token_hash=token_hash,
        token_prefix=prefix,
        connection_state=(
            "disconnected"
            if telemetry_config(connector.config_json).transport == "mqtt"
            else "not_configured"
        ),
    )
    session.add(endpoint)
    session.flush()
    return endpoint


def rotate_token(endpoint: MachineIntakeSource) -> str:
    """Issue a new gateway token. The previous token stops working at once."""

    plaintext, token_hash, prefix = issue_token()
    endpoint.token_hash = token_hash
    endpoint.token_prefix = prefix
    endpoint.updated_at = utcnow()
    return plaintext


def mqtt_password(session: Session, connector: ConnectorConfig) -> str | None:
    """The broker password, read under the connector's credential and account policy."""

    from backend.core.connectors.security.accounts import load_connector_credentials

    credentials = load_connector_credentials(session, connector, background=True)
    password = credentials.get("password")
    return password if isinstance(password, str) and password else None


def authenticate_token(session: Session, plaintext: str) -> MachineIntakeSource | None:
    """The endpoint a bearer token belongs to, or None for any unknown token."""

    if not plaintext.startswith(TOKEN_PREFIX) or len(plaintext) > 128:
        return None
    digest = hash_token(plaintext)
    endpoint = session.exec(
        select(MachineIntakeSource).where(col(MachineIntakeSource.token_hash) == digest)
    ).first()
    if endpoint is None or not hmac.compare_digest(endpoint.token_hash, digest):
        return None
    return endpoint


def connector_for(session: Session, endpoint: MachineIntakeSource) -> ConnectorConfig | None:
    """The machine telemetry connector that owns ``endpoint``. Read in its tenant scope."""

    connector = session.get(ConnectorConfig, endpoint.connector_config_id)
    if connector is None or connector.connector_type != CONNECTOR_TYPE:
        return None
    return connector


class IngestionBlocked(RuntimeError):
    """Project policy or state forbids accepting this source's messages."""


def ensure_ingestion_allowed(session: Session, connector: ConnectorConfig) -> None:
    """Apply the same workspace-sync policy a connector webhook is held to.

    A stopped pipeline does not block receiving: messages wait in the ledger
    and the pipeline applies them when it runs again.
    """

    if connector.status == "disconnected":
        raise IngestionBlocked("This machine telemetry connector is disconnected.")
    project = session.get(Project, connector.project_id)
    if project is None or project.owner_id is None:
        raise IngestionBlocked("The project for this connector is unavailable.")
    try:
        enforce_project_policy(
            session,
            project_id=connector.project_id,
            operation=ProjectPolicyOperation.WORKSPACE_SYNC,
            actor_id=project.owner_id,
        )
    except ProjectPolicyError as exc:
        raise IngestionBlocked(f"Project policy blocks ingestion: {exc}") from exc


@dataclass(frozen=True)
class SourceHealth:
    status: str
    detail: str


def assess_health(
    endpoint: MachineIntakeSource,
    *,
    transport: str,
    now: datetime | None = None,
) -> SourceHealth:
    """One plain-language verdict from the counters and heartbeat the worker keeps."""

    now = now or utcnow()
    if endpoint.last_error_at is not None and (
        endpoint.last_flush_at is None or endpoint.last_error_at >= endpoint.last_flush_at
    ):
        reason = endpoint.last_error or "The last batch could not be stored."
        return SourceHealth(
            "throttled" if reason.startswith(THROTTLED_PREFIX) else "failing", reason
        )
    if transport == "mqtt":
        heartbeat = _aware(endpoint.worker_heartbeat_at)
        if heartbeat is None or now - heartbeat > WORKER_STALE_AFTER:
            return SourceHealth(
                "stalled", "No intake worker has reported for this source recently."
            )
        if endpoint.connection_state != "connected":
            return SourceHealth(
                "disconnected", f"Broker connection is {endpoint.connection_state}."
            )
    last = _aware(endpoint.last_message_at)
    if last is None:
        return SourceHealth("waiting", "No messages received yet.")
    if now - last > QUIET_AFTER:
        return SourceHealth("quiet", "No message has arrived in the last 10 minutes.")
    return SourceHealth("healthy", "Receiving messages.")


def health_summary(endpoint: MachineIntakeSource, *, transport: str) -> dict[str, Any]:
    """The endpoint's health as plain JSON, for API reads and pipeline node counts."""

    verdict = assess_health(endpoint, transport=transport)
    return {
        "status": verdict.status,
        "detail": verdict.detail,
        "transport": transport,
        "token_prefix": endpoint.token_prefix,
        "connection_state": endpoint.connection_state,
        "last_message_at": _iso(endpoint.last_message_at),
        "last_flush_at": _iso(endpoint.last_flush_at),
        "last_connected_at": _iso(endpoint.last_connected_at),
        "last_error": endpoint.last_error,
        "last_error_at": _iso(endpoint.last_error_at),
        "messages_received": endpoint.messages_received,
        "messages_accepted": endpoint.messages_accepted,
        "messages_duplicate": endpoint.messages_duplicate,
        "messages_ignored": endpoint.messages_ignored,
        "messages_rejected": endpoint.messages_rejected,
        "rejection_counts": dict(endpoint.rejection_counts or {}),
    }


def _iso(value: datetime | None) -> str | None:
    aware = _aware(value)
    return aware.isoformat() if aware is not None else None


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


__all__ = [
    "CONNECTOR_TYPE",
    "QUIET_AFTER",
    "TOKEN_PREFIX",
    "WORKER_STALE_AFTER",
    "IngestionBlocked",
    "MqttSettings",
    "SourceContext",
    "SourceHealth",
    "TelemetryConfig",
    "assess_health",
    "authenticate_token",
    "connector_for",
    "endpoint_for",
    "ensure_endpoint",
    "ensure_ingestion_allowed",
    "health_summary",
    "issue_token",
    "mqtt_password",
    "rotate_token",
    "telemetry_config",
]
