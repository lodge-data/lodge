"""Migrations 0783 and 0784 never drop or widen a schedule a connection held.

0783 (expand) writes a labelled schedule's scope as ``start_node_keys`` and keeps
the label for the release still running. 0784 (contract): a connection still
marked to sync on a schedule whose schedule never moved to a pipeline gets it as
an interval trigger on a pipeline that syncs it, scoped to that pipeline's sync
steps. With no such pipeline the migration stops and names
the connections. Interval and cron triggers that still name a connection get
that scope as explicit start steps instead. A labelled schedule no step of its
pipeline syncs the connection for is turned off by both, never widened to the
whole pipeline.
"""

from __future__ import annotations

import importlib
import json
import uuid
from collections.abc import Iterator

import pytest
import sqlalchemy as sa
from sqlalchemy.engine import Engine

pytestmark = pytest.mark.integration

MIGRATION = importlib.import_module("backend.migrations.versions.0784_drop_connection_schedules")
EXPAND = importlib.import_module("backend.migrations.versions.0783_connections_have_no_schedule")

_SCHEMA = (
    "CREATE TABLE connector_configs (id uuid PRIMARY KEY, tenant_id uuid, "
    "project_id uuid NOT NULL, connector_type varchar(64) NOT NULL, "
    "auto_sync_enabled boolean NOT NULL DEFAULT false, sync_interval_minutes integer, "
    "next_sync_at timestamptz)",
    "CREATE TABLE managed_pipeline_definitions (id uuid PRIMARY KEY, tenant_id uuid, "
    "project_id uuid NOT NULL, project_branch_id uuid, archived_at timestamptz, "
    "created_at timestamptz NOT NULL DEFAULT now())",
    "CREATE TABLE managed_pipeline_nodes (id uuid PRIMARY KEY DEFAULT gen_random_uuid(), "
    "definition_id uuid NOT NULL, node_key varchar(128) NOT NULL, "
    "node_type varchar(64) NOT NULL, config jsonb NOT NULL DEFAULT '{}', "
    "enabled boolean NOT NULL DEFAULT true)",
    "CREATE TABLE managed_pipeline_triggers (id uuid PRIMARY KEY, tenant_id uuid, "
    "project_id uuid NOT NULL, project_branch_id uuid, definition_id uuid NOT NULL, "
    "trigger_key varchar(128) NOT NULL, trigger_type varchar(64) NOT NULL, "
    "display_name varchar(256) NOT NULL, config jsonb NOT NULL DEFAULT '{}', "
    "enabled boolean NOT NULL DEFAULT true, next_fire_at timestamptz)",
)


@pytest.fixture
def schema(owner_engine: Engine) -> Iterator[sa.Connection]:
    name = f"connection_schedules_0784_{uuid.uuid4().hex}"
    with owner_engine.connect() as connection:
        connection.execute(sa.text(f'CREATE SCHEMA "{name}"'))
        connection.execute(sa.text(f'SET search_path TO "{name}"'))
        for statement in _SCHEMA:
            connection.execute(sa.text(statement))
        connection.commit()
        try:
            yield connection
        finally:
            connection.rollback()
            connection.execute(sa.text(f'DROP SCHEMA "{name}" CASCADE'))
            connection.commit()


def _connector(connection, project_id, *, scheduled=True, minutes=30):
    connector_id = uuid.uuid4()
    connection.execute(
        sa.text(
            "INSERT INTO connector_configs (id, project_id, connector_type, auto_sync_enabled, "
            "sync_interval_minutes, next_sync_at) VALUES (:id, :p, 'github', :on, :m, "
            "'2026-10-30T12:00:00Z')"
        ),
        {"id": connector_id, "p": project_id, "on": scheduled, "m": minutes},
    )
    return connector_id


def _pipeline(connection, project_id, connector_id, *, node_keys=("sync_issues",)):
    definition_id = uuid.uuid4()
    connection.execute(
        sa.text("INSERT INTO managed_pipeline_definitions (id, project_id) VALUES (:id, :p)"),
        {"id": definition_id, "p": project_id},
    )
    for key in node_keys:
        connection.execute(
            sa.text(
                "INSERT INTO managed_pipeline_nodes (definition_id, node_key, node_type, config) "
                "VALUES (:d, :k, 'connector_sync', jsonb_build_object('connector_id', :c))"
            ),
            {"d": definition_id, "k": key, "c": str(connector_id)},
        )
    return definition_id


def _triggers(connection, definition_id):
    return connection.execute(
        sa.text(
            "SELECT trigger_type, config, next_fire_at FROM managed_pipeline_triggers "
            "WHERE definition_id = :d"
        ),
        {"d": definition_id},
    ).all()


def _schedule(connection, project_id, definition_id, kind, config):
    connection.execute(
        sa.text(
            "INSERT INTO managed_pipeline_triggers (id, project_id, definition_id, "
            "trigger_key, trigger_type, display_name, config) VALUES "
            "(gen_random_uuid(), :p, :d, :k, :t, :t, CAST(:c AS jsonb))"
        ),
        {"p": project_id, "d": definition_id, "k": kind, "t": kind, "c": json.dumps(config)},
    )


def _schedules(connection, definition_id):
    return {
        kind: (config, enabled)
        for kind, config, enabled in connection.execute(
            sa.text(
                "SELECT trigger_type, config, enabled FROM managed_pipeline_triggers "
                "WHERE definition_id = :d"
            ),
            {"d": definition_id},
        ).all()
    }


def test_expand_scopes_labelled_schedules_and_keeps_the_label(schema):
    project_id = uuid.uuid4()
    connector_id = _connector(schema, project_id, scheduled=False)
    other = _connector(schema, project_id, scheduled=False)
    definition_id = _pipeline(schema, project_id, connector_id, node_keys=("b_sync", "a_sync"))
    schema.execute(
        sa.text(
            "INSERT INTO managed_pipeline_nodes (definition_id, node_key, node_type, config) "
            "VALUES (:d, 'other_sync', 'connector_sync', jsonb_build_object('connector_id', :c))"
        ),
        {"d": definition_id, "c": str(other)},
    )
    _schedule(
        schema,
        project_id,
        definition_id,
        "interval",
        {"interval_minutes": 60, "connector_id": str(connector_id)},
    )
    _schedule(
        schema,
        project_id,
        definition_id,
        "cron",
        {"schedule": "0 9 * * *", "connector_id": str(connector_id), "start_node_keys": ["x"]},
    )

    schema.execute(sa.text(EXPAND.SCOPE_LEGACY_SCHEDULES))
    schema.execute(sa.text(EXPAND.HOLD_UNMATCHED_SCHEDULES))

    schedules = _schedules(schema, definition_id)
    # The release still running reads start_node_keys before the label, so the
    # schedule starts only at this connection's steps on both releases.
    assert schedules["interval"] == (
        {
            "interval_minutes": 60,
            "connector_id": str(connector_id),
            "start_node_keys": ["a_sync", "b_sync"],
        },
        True,
    )
    assert schedules["cron"] == (
        {"schedule": "0 9 * * *", "connector_id": str(connector_id), "start_node_keys": ["x"]},
        True,
    )


@pytest.mark.parametrize("migration", [EXPAND, MIGRATION], ids=["0783", "0784"])
def test_a_label_no_step_matches_turns_the_schedule_off(schema, migration):
    project_id = uuid.uuid4()
    synced = _connector(schema, project_id, scheduled=False)
    gone = _connector(schema, project_id, scheduled=False)
    definition_id = _pipeline(schema, project_id, synced)
    config = {"interval_minutes": 60, "connector_id": str(gone)}
    _schedule(schema, project_id, definition_id, "interval", config)

    schema.execute(sa.text(migration.HOLD_UNMATCHED_SCHEDULES))
    schema.execute(sa.text(migration.SCOPE_LEGACY_SCHEDULES))

    [(config, enabled)] = _schedules(schema, definition_id).values()
    assert enabled is False
    assert "start_node_keys" not in config


def test_an_unmoved_schedule_becomes_a_scoped_interval_on_a_pipeline_that_syncs_it(schema):
    project_id = uuid.uuid4()
    connector_id = _connector(schema, project_id, minutes=45)
    definition_id = _pipeline(schema, project_id, connector_id)
    idle = _connector(schema, project_id, scheduled=False)
    _pipeline(schema, project_id, idle)

    schema.execute(sa.text(MIGRATION.MOVE_UNMOVED_SCHEDULES))

    [(kind, config, next_fire_at)] = _triggers(schema, definition_id)
    assert kind == "interval"
    assert config == {
        "interval_minutes": 45,
        "start_node_keys": ["sync_issues"],
        "system_default": True,
    }
    assert next_fire_at.isoformat().startswith("2026-10-30T12:00:00")
    # Running it again changes nothing.
    schema.execute(sa.text(MIGRATION.MOVE_UNMOVED_SCHEDULES))
    assert len(_triggers(schema, definition_id)) == 1


def test_a_schedule_no_pipeline_can_hold_stops_the_migration_naming_it(schema):
    project_id = uuid.uuid4()
    held = _connector(schema, project_id)
    _pipeline(schema, project_id, held)
    orphan = _connector(schema, project_id)

    with pytest.raises(sa.exc.DBAPIError) as raised:
        schema.execute(sa.text(MIGRATION.MOVE_UNMOVED_SCHEDULES))

    message = str(raised.value)
    assert "1 connection(s) still sync on a schedule but no pipeline syncs them" in message
    assert str(orphan) in message


def test_a_schedule_naming_a_connection_gets_explicit_start_steps(schema):
    project_id = uuid.uuid4()
    connector_id = _connector(schema, project_id, scheduled=False)
    definition_id = _pipeline(schema, project_id, connector_id, node_keys=("b_sync", "a_sync"))
    for kind, config in (
        ("interval", {"interval_minutes": 60, "connector_id": str(connector_id)}),
        (
            "cron",
            {"schedule": "0 9 * * *", "connector_id": str(connector_id), "target_node_keys": ["x"]},
        ),
    ):
        schema.execute(
            sa.text(
                "INSERT INTO managed_pipeline_triggers (id, project_id, definition_id, "
                "trigger_key, trigger_type, display_name, config) VALUES "
                "(gen_random_uuid(), :p, :d, :k, :t, :t, CAST(:c AS jsonb))"
            ),
            {
                "p": project_id,
                "d": definition_id,
                "k": kind,
                "t": kind,
                "c": json.dumps(config),
            },
        )

    schema.execute(sa.text(MIGRATION.SCOPE_LEGACY_SCHEDULES))

    configs = {kind: config for kind, config, _ in _triggers(schema, definition_id)}
    assert configs["interval"] == {"interval_minutes": 60, "start_node_keys": ["a_sync", "b_sync"]}
    # An explicit scope wins and is left alone; only the label goes.
    assert configs["cron"] == {"schedule": "0 9 * * *", "target_node_keys": ["x"]}
