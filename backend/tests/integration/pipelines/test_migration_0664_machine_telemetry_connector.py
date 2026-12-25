"""Migration 0664 turns machine intake sources into connectors without breaking a live feed.

A source's token hash, endpoint id and counters must survive unchanged (gateways
keep their tokens and MQTT client ids), its configuration must move onto a
``machine_telemetry`` connector, its stream tables must follow the connector,
and both cursors must start where the old ingestion path stopped so nothing is
applied twice or skipped.
"""

from __future__ import annotations

import importlib
import json
import uuid
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy.engine import Engine

from backend.core.connectors.security.crypto import decrypt_credentials, encrypt_credentials
from backend.modules.machine_intake.profiles import machine_cell_profile
from backend.modules.machine_intake.sources import telemetry_config

pytestmark = pytest.mark.integration

MIGRATION = importlib.import_module("backend.migrations.versions.0664_machine_telemetry_connector")
NOW = datetime(2026, 10, 16, 12, 0, tzinfo=timezone.utc)

_LEGACY_SCHEMA = (
    "CREATE TABLE projects (id uuid PRIMARY KEY, tenant_id uuid)",
    "CREATE TABLE connector_configs (id uuid PRIMARY KEY, tenant_id uuid, "
    "project_id uuid NOT NULL, connector_type varchar(64) NOT NULL, "
    "display_name varchar(256) NOT NULL DEFAULT '', credentials_encrypted text NOT NULL, "
    "config_json jsonb, status varchar(32) NOT NULL DEFAULT 'active', "
    "created_at timestamp NOT NULL, updated_at timestamp NOT NULL, "
    "auto_sync_enabled boolean NOT NULL DEFAULT false, "
    "consecutive_failures integer NOT NULL DEFAULT 0)",
    "CREATE TABLE machine_intake_sources (id uuid PRIMARY KEY, tenant_id uuid, "
    "project_id uuid NOT NULL REFERENCES projects(id), name varchar(128) NOT NULL, "
    "status varchar(16) NOT NULL DEFAULT 'active', token_hash varchar(64) NOT NULL, "
    "token_prefix varchar(16) NOT NULL, mqtt_config jsonb, mqtt_password_encrypted text, "
    "mapping_config jsonb NOT NULL, created_by uuid, "
    "connection_state varchar(16) NOT NULL DEFAULT 'not_configured', "
    "messages_received bigint NOT NULL DEFAULT 0, created_at timestamp NOT NULL, "
    "updated_at timestamp NOT NULL, "
    "CONSTRAINT ck_machine_intake_source_status CHECK (status IN ('active','paused')))",
    "CREATE UNIQUE INDEX uq_machine_intake_source_name ON machine_intake_sources "
    "(project_id, name)",
    "CREATE TABLE machine_raw_envelopes (id uuid PRIMARY KEY, source_id uuid NOT NULL "
    "REFERENCES machine_intake_sources(id), received_at timestamptz NOT NULL, "
    "disposition varchar(16) NOT NULL)",
    "CREATE TABLE data_tables (id uuid PRIMARY KEY, project_id uuid NOT NULL, "
    "source_path text, source_filename text, connector_config_id uuid, "
    "live_transaction_id uuid)",
    "CREATE TABLE tabular_ontology_mappings (id uuid PRIMARY KEY, datatable_id uuid NOT NULL, "
    "status varchar(32) NOT NULL, mapping_config jsonb NOT NULL)",
    "CREATE TABLE connector_stream_states (connector_id uuid NOT NULL, "
    "stream_name varchar(256) NOT NULL, state_json jsonb NOT NULL DEFAULT '{}', "
    "updated_at timestamptz NOT NULL DEFAULT now(), tenant_id uuid, "
    "PRIMARY KEY (connector_id, stream_name))",
)


@pytest.fixture
def legacy_schema(owner_engine: Engine) -> Iterator[tuple[sa.Connection, MigrationContext]]:
    """A schema before 0664: intake sources holding their own config, no connectors for them."""

    schema = f"machine_telemetry_0664_{uuid.uuid4().hex}"
    with owner_engine.connect() as connection:
        connection.execute(sa.text(f'CREATE SCHEMA "{schema}"'))
        connection.execute(sa.text(f'SET search_path TO "{schema}"'))
        for statement in _LEGACY_SCHEMA:
            connection.execute(sa.text(statement))
        connection.commit()
        try:
            yield connection, MigrationContext.configure(connection)
        finally:
            connection.rollback()
            connection.execute(sa.text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
            connection.commit()


def _source(connection: sa.Connection, project_id: uuid.UUID, **values: object) -> uuid.UUID:
    source_id = uuid.uuid4()
    row = {
        "id": source_id,
        "tenant": values.get("tenant_id"),
        "project": project_id,
        "name": values["name"],
        "status": values.get("status", "active"),
        "hash": values["token_hash"],
        "mqtt": json.dumps(values["mqtt"]) if values.get("mqtt") else None,
        "password": values.get("password"),
        "mapping": json.dumps(values.get("mapping", machine_cell_profile())),
        "received": values.get("received", 0),
        "now": NOW.replace(tzinfo=None),
    }
    connection.execute(
        sa.text(
            "INSERT INTO machine_intake_sources (id, tenant_id, project_id, name, status, "
            "token_hash, token_prefix, mqtt_config, mqtt_password_encrypted, mapping_config, "
            "messages_received, created_at, updated_at) VALUES (:id, :tenant, :project, :name, "
            ":status, :hash, 'mti_abc123', CAST(:mqtt AS jsonb), :password, "
            "CAST(:mapping AS jsonb), :received, :now, :now)"
        ),
        row,
    )
    return source_id


def _stream_table(
    connection: sa.Connection, project_id: uuid.UUID, source_id: uuid.UUID, stream: str
) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
    table_id, mapping_id, head = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    path = f"machine-intake:{source_id}:{stream}"
    connection.execute(
        sa.text(
            "INSERT INTO data_tables (id, project_id, source_path, source_filename, "
            "live_transaction_id) VALUES (:id, :project, :path, :path, :head)"
        ),
        {"id": table_id, "project": project_id, "path": path, "head": head},
    )
    config = {
        "entity_type": stream.rstrip("s"),
        "identity_columns": ["entity_key"],
        "observation_bindings": {"state": {"value_column": "execution"}},
    }
    connection.execute(
        sa.text(
            "INSERT INTO tabular_ontology_mappings VALUES (:id, :table, 'active', "
            "CAST(:config AS jsonb))"
        ),
        {"id": mapping_id, "table": table_id, "config": json.dumps(config)},
    )
    return table_id, mapping_id, head


def _envelope(
    connection: sa.Connection, source_id: uuid.UUID, at: datetime, disposition: str
) -> uuid.UUID:
    envelope_id = uuid.uuid4()
    connection.execute(
        sa.text("INSERT INTO machine_raw_envelopes VALUES (:id, :source, :at, :disposition)"),
        {"id": envelope_id, "source": source_id, "at": at, "disposition": disposition},
    )
    return envelope_id


def _upgrade(connection: sa.Connection, context: MigrationContext, monkeypatch) -> None:
    connection.commit()
    monkeypatch.setattr(MIGRATION, "op", Operations(context))
    with context.begin_transaction():
        MIGRATION.upgrade()


def _one(connection: sa.Connection, sql: str, **params: object) -> dict:
    return dict(connection.execute(sa.text(sql), params).mappings().one())


def test_an_https_gateway_keeps_its_token_and_its_tables_follow_the_new_connector(
    legacy_schema, monkeypatch: pytest.MonkeyPatch
) -> None:
    connection, context = legacy_schema
    assert MIGRATION.down_revision == "0663"
    project_id, tenant_id = uuid.uuid4(), uuid.uuid4()
    connection.execute(sa.text("INSERT INTO projects (id) VALUES (:id)"), {"id": project_id})
    source_id = _source(
        connection,
        project_id,
        tenant_id=tenant_id,
        name="Halvard telemetry HTTPS gateway",
        token_hash="a" * 64,
        received=42,
    )
    machines, machines_mapping, machines_head = _stream_table(
        connection, project_id, source_id, "machines"
    )
    parts, parts_mapping, _ = _stream_table(connection, project_id, source_id, "parts")
    _envelope(connection, source_id, NOW - timedelta(minutes=5), "accepted")
    last = _envelope(connection, source_id, NOW - timedelta(minutes=1), "ignored")
    _envelope(connection, source_id, NOW, "rejected")

    _upgrade(connection, context, monkeypatch)

    endpoint = _one(
        connection,
        "SELECT id, token_hash, connector_config_id, messages_received "
        "FROM machine_intake_sources",
    )
    assert (endpoint["id"], endpoint["token_hash"], endpoint["messages_received"]) == (
        source_id,
        "a" * 64,
        42,
    )
    connector = _one(
        connection,
        "SELECT * FROM connector_configs WHERE id = :id",
        id=endpoint["connector_config_id"],
    )
    assert connector["connector_type"] == "machine_telemetry"
    assert connector["display_name"] == "Halvard telemetry HTTPS gateway"
    assert (connector["tenant_id"], connector["project_id"]) == (tenant_id, project_id)
    assert connector["status"] == "active"
    config = telemetry_config(connector["config_json"])
    assert config.transport == "https_push" and config.mqtt is None
    assert [s.name for s in config.intake_mapping().streams][0] == "machines"
    assert decrypt_credentials(connector["credentials_encrypted"]) == {}

    table = _one(connection, "SELECT * FROM data_tables WHERE id = :id", id=machines)
    expected_path = f"machine-telemetry:{connector['id']}:machines"
    assert (table["source_path"], table["source_filename"]) == (expected_path, expected_path)
    assert table["connector_config_id"] == connector["id"]

    cursor = _one(
        connection,
        "SELECT * FROM datatable_read_cursors WHERE consumer_id = :m",
        m=machines_mapping,
    )
    assert (cursor["consumer_kind"], cursor["datatable_id"], cursor["transaction_id"]) == (
        "observation_mapping",
        machines,
        machines_head,
    )
    states = {
        row["stream_name"]: row
        for row in connection.execute(sa.text("SELECT * FROM connector_stream_states"))
        .mappings()
        .all()
    }
    assert set(states) == {"messages", "stream:machines", "stream:parts"}
    for state in states.values():
        assert state["connector_id"] == connector["id"]
        assert state["state_json"]["envelope_id"] == str(last)

    machines_config = _one(
        connection, "SELECT mapping_config FROM tabular_ontology_mappings WHERE id = :m",
        m=machines_mapping,
    )["mapping_config"]
    bindings = machines_config["observation_bindings"]
    assert bindings["state"] == {"value_column": "execution"}
    assert {rule["relationship_type"] for rule in bindings["relationships"]} == {
        "worked_on",
        "served_machine",
        "handled_part",
    }
    parts_config = _one(
        connection, "SELECT mapping_config FROM tabular_ontology_mappings WHERE id = :m",
        m=parts_mapping,
    )["mapping_config"]
    moved = next(
        rule
        for rule in parts_config["observation_bindings"]["relationships"]
        if rule["relationship_type"] == "moved_to_station"
    )
    assert moved["target_entity_types"] == ["machine", "location"]
    assert parts in {
        row[0]
        for row in connection.execute(
            sa.text("SELECT datatable_id FROM datatable_read_cursors")
        ).all()
    }

    columns = {
        row[0]
        for row in connection.execute(
            sa.text(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_name = 'machine_intake_sources' AND table_schema = current_schema()"
            )
        ).all()
    }
    retired = {"name", "status", "mqtt_config", "mqtt_password_encrypted", "mapping_config"}
    assert not columns & retired
    assert "connector_config_id" in columns


def test_a_broker_source_keeps_its_password_and_a_paused_one_stays_closed(
    legacy_schema, monkeypatch: pytest.MonkeyPatch
) -> None:
    connection, context = legacy_schema
    project_id = uuid.uuid4()
    connection.execute(sa.text("INSERT INTO projects (id) VALUES (:id)"), {"id": project_id})
    password = encrypt_credentials({"password": "broker-secret"})
    broker = _source(
        connection,
        project_id,
        name="Plant broker",
        token_hash="b" * 64,
        mqtt={"host": "broker.example.com", "port": 8883, "tls": True, "username": "lodge"},
        password=password,
    )
    paused = _source(
        connection, project_id, name="Retired gateway", token_hash="c" * 64, status="paused"
    )

    _upgrade(connection, context, monkeypatch)

    def connector_of(source_id: uuid.UUID) -> dict:
        return _one(
            connection,
            "SELECT c.* FROM connector_configs c JOIN machine_intake_sources s "
            "ON s.connector_config_id = c.id WHERE s.id = :s",
            s=source_id,
        )

    mqtt = connector_of(broker)
    config = telemetry_config(mqtt["config_json"], has_password=True)
    assert config.transport == "mqtt" and config.mqtt is not None
    assert (config.mqtt.host, config.mqtt.port, config.mqtt.tls) == (
        "broker.example.com",
        8883,
        True,
    )
    assert decrypt_credentials(mqtt["credentials_encrypted"]) == {"password": "broker-secret"}
    assert connector_of(paused)["status"] == "disconnected"
    # A source that never received a message has no cursor: its first window reads everything.
    assert connection.execute(sa.text("SELECT count(*) FROM connector_stream_states")).scalar() == 0
