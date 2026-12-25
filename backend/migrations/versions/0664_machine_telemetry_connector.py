"""Machine telemetry becomes a connector; live pipeline steps get table read cursors.

Every machine intake source becomes a ``machine_telemetry`` connector that owns
its name, transport, broker settings, broker password and stream mapping. The
source row stays as the connector's receive endpoint: its id, token hash and
counters are unchanged, so gateway tokens keep working and MQTT client ids stay
stable. Stream tables are re-pointed to the connector, the connector's cursor
starts after the last message already applied, and each mapping's cursor starts
at its table's head, so the first live window applies only messages that arrive
after this migration. Relationship rules move into each table's mapping as
relationship bindings, which is where the pipeline's mapping step reads them.

Revision ID: 0664
Revises: 0663
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Any

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from backend.core.db.tenant_policies import install_statements, tenant_tables

revision = "0664"
down_revision = "0663"
branch_labels = None
depends_on = None

_OLD_PREFIX = "machine-intake"
_NEW_PREFIX = "machine-telemetry"
_STREAM_STATE = "messages"
_STREAM_MARK_PREFIX = "stream:"


def upgrade() -> None:
    _create_read_cursors()
    op.add_column(
        "machine_intake_sources",
        sa.Column("connector_config_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    _migrate_sources(op.get_bind())
    op.alter_column("machine_intake_sources", "connector_config_id", nullable=False)
    op.create_foreign_key(
        "fk_machine_intake_sources_connector_config",
        "machine_intake_sources",
        "connector_configs",
        ["connector_config_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_index(
        "uq_machine_intake_source_connector",
        "machine_intake_sources",
        ["connector_config_id"],
        unique=True,
    )
    op.drop_index("uq_machine_intake_source_name", table_name="machine_intake_sources")
    op.drop_constraint(
        "ck_machine_intake_source_status", "machine_intake_sources", type_="check"
    )
    for column in (
        "name",
        "status",
        "mqtt_config",
        "mqtt_password_encrypted",
        "mapping_config",
        "created_by",
    ):
        op.drop_column("machine_intake_sources", column)


def _create_read_cursors() -> None:
    op.create_table(
        "datatable_read_cursors",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("consumer_kind", sa.String(length=32), nullable=False),
        sa.Column("consumer_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("datatable_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("transaction_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["datatable_id"], ["data_tables.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "uq_datatable_read_cursor_consumer",
        "datatable_read_cursors",
        ["consumer_kind", "consumer_id", "datatable_id"],
        unique=True,
    )
    op.create_index(
        "ix_datatable_read_cursors_project_id", "datatable_read_cursors", ["project_id"]
    )
    op.create_index(
        "ix_datatable_read_cursors_datatable_id", "datatable_read_cursors", ["datatable_id"]
    )
    op.create_index(
        "ix_datatable_read_cursors_tenant_id", "datatable_read_cursors", ["tenant_id"]
    )
    for table in tenant_tables(op.get_bind()):
        if table.name == "datatable_read_cursors":
            for statement in install_statements(table):
                op.execute(statement)


def _migrate_sources(bind: Any) -> None:
    sources = bind.execute(
        sa.text(
            "SELECT id, tenant_id, project_id, name, status, mqtt_config, "
            "mqtt_password_encrypted, mapping_config, created_at "
            "FROM machine_intake_sources ORDER BY created_at, id"
        )
    ).mappings().all()
    if not sources:
        return
    from backend.core.connectors.security.crypto import encrypt_credentials

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    for source in sources:
        connector_id = uuid.uuid4()
        mapping = _as_dict(source["mapping_config"])
        mqtt = _as_dict(source["mqtt_config"]) if source["mqtt_config"] is not None else None
        config: dict[str, Any] = {
            "transport": "mqtt" if mqtt else "https_push",
            "mapping": mapping,
        }
        if mqtt:
            config["mqtt"] = mqtt
        bind.execute(
            sa.text(
                "INSERT INTO connector_configs (id, tenant_id, project_id, connector_type, "
                "display_name, credentials_encrypted, config_json, status, created_at, "
                "updated_at, auto_sync_enabled, consecutive_failures) VALUES (:id, :tenant, "
                ":project, 'machine_telemetry', :name, :credentials, CAST(:config AS jsonb), "
                ":status, :created, :now, false, 0)"
            ),
            {
                "id": connector_id,
                "tenant": source["tenant_id"],
                "project": source["project_id"],
                "name": source["name"],
                "credentials": source["mqtt_password_encrypted"] or encrypt_credentials({}),
                "config": json.dumps(config),
                "status": "disconnected" if source["status"] == "paused" else "active",
                "created": source["created_at"],
                "now": now,
            },
        )
        bind.execute(
            sa.text("UPDATE machine_intake_sources SET connector_config_id = :c WHERE id = :s"),
            {"c": connector_id, "s": source["id"]},
        )
        streams = _repoint_tables(bind, source, connector_id, mapping, now)
        _start_connector_cursor(bind, source, connector_id, streams, now)


def _repoint_tables(
    bind: Any, source: Any, connector_id: uuid.UUID, mapping: dict[str, Any], now: datetime
) -> list[str]:
    """Move the source's stream tables to the connector; the streams that have one."""
    old = f"{_OLD_PREFIX}:{source['id']}:"
    tables = bind.execute(
        sa.text(
            "SELECT id, source_path, live_transaction_id FROM data_tables "
            "WHERE project_id = :p AND starts_with(source_path, :old)"
        ),
        {"p": source["project_id"], "old": old},
    ).mappings().all()
    bindings = _relationship_bindings(mapping)
    streams: list[str] = []
    for table in tables:
        stream = str(table["source_path"])[len(old):]
        streams.append(stream)
        new_path = f"{_NEW_PREFIX}:{connector_id}:{stream}"
        bind.execute(
            sa.text(
                "UPDATE data_tables SET source_path = :path, source_filename = :path, "
                "connector_config_id = :c WHERE id = :t"
            ),
            {"path": new_path, "c": connector_id, "t": table["id"]},
        )
        mappings = bind.execute(
            sa.text(
                "SELECT id, mapping_config FROM tabular_ontology_mappings "
                "WHERE datatable_id = :t AND status = 'active'"
            ),
            {"t": table["id"]},
        ).mappings().all()
        for row in mappings:
            config = _as_dict(row["mapping_config"])
            relationships = bindings.get(stream)
            if relationships:
                observation = dict(config.get("observation_bindings") or {})
                observation["relationships"] = relationships
                config["observation_bindings"] = observation
                bind.execute(
                    sa.text(
                        "UPDATE tabular_ontology_mappings "
                        "SET mapping_config = CAST(:config AS jsonb) WHERE id = :m"
                    ),
                    {"config": json.dumps(config), "m": row["id"]},
                )
            bind.execute(
                sa.text(
                    "INSERT INTO datatable_read_cursors (id, tenant_id, project_id, "
                    "consumer_kind, consumer_id, datatable_id, transaction_id, created_at, "
                    "updated_at) VALUES (:id, :tenant, :project, 'observation_mapping', :m, "
                    ":t, :tx, :now, :now)"
                ),
                {
                    "id": uuid.uuid4(),
                    "tenant": source["tenant_id"],
                    "project": source["project_id"],
                    "m": row["id"],
                    "t": table["id"],
                    "tx": table["live_transaction_id"],
                    "now": now,
                },
            )
    return streams


def _start_connector_cursor(
    bind: Any, source: Any, connector_id: uuid.UUID, streams: list[str], now: datetime
) -> None:
    """Start the connector's cursor, and each stream table's mark, at the last message
    the old path applied, so no message is applied twice and none is skipped."""
    last = bind.execute(
        sa.text(
            "SELECT id, received_at FROM machine_raw_envelopes WHERE source_id = :s "
            "AND disposition IN ('accepted', 'ignored') "
            "ORDER BY received_at DESC, id DESC LIMIT 1"
        ),
        {"s": source["id"]},
    ).mappings().first()
    if last is None:
        return
    received_at = last["received_at"]
    if received_at.tzinfo is None:
        received_at = received_at.replace(tzinfo=timezone.utc)
    state = {"received_at": received_at.isoformat(), "envelope_id": str(last["id"])}
    for name in (_STREAM_STATE, *(f"{_STREAM_MARK_PREFIX}{stream}" for stream in streams)):
        bind.execute(
            sa.text(
                "INSERT INTO connector_stream_states (connector_id, stream_name, state_json, "
                "updated_at, tenant_id) VALUES (:c, :name, CAST(:state AS jsonb), :now, :tenant)"
            ),
            {
                "c": connector_id,
                "name": name,
                "state": json.dumps(state),
                "now": now,
                "tenant": source["tenant_id"],
            },
        )


def _relationship_bindings(mapping: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    """Each stream's relationship rules as mapping relationship bindings."""

    streams = [stream for stream in mapping.get("streams") or [] if isinstance(stream, dict)]
    types = {str(stream.get("name")): str(stream.get("entity_type")) for stream in streams}
    out: dict[str, list[dict[str, Any]]] = {}
    for stream in streams:
        rules = []
        for rel in stream.get("relationships") or []:
            names = [rel.get("target_stream"), *(rel.get("fallback_streams") or [])]
            targets = list(dict.fromkeys(types[name] for name in names if name in types))
            if not targets:
                continue
            rule: dict[str, Any] = {
                "relationship_type": rel["relationship_type"],
                "column": rel["field"],
                "target_entity_types": targets,
            }
            if rel.get("display_name"):
                rule["display_name"] = rel["display_name"]
            rules.append(rule)
        if rules:
            out[str(stream.get("name"))] = rules
    return out


def _as_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, str):
        value = json.loads(value)
    return dict(value or {})


def downgrade() -> None:
    raise NotImplementedError(
        "0664 moves machine intake configuration into connectors; restore from backup "
        "rather than downgrading."
    )
