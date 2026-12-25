"""Migration 0919 resumes connections a refused item stopped, and only those."""

from __future__ import annotations

import importlib
import uuid
from collections.abc import Iterator

import pytest
import sqlalchemy as sa
from sqlalchemy.engine import Engine

pytestmark = pytest.mark.integration

MIGRATION = importlib.import_module("backend.migrations.versions.0919_resume_item_stopped")


@pytest.fixture
def connection(owner_engine: Engine) -> Iterator[sa.Connection]:
    """A scratch schema holding only the connector columns the migration reads."""
    schema = f"resume_0919_{uuid.uuid4().hex}"
    with owner_engine.connect() as conn:
        conn.execute(sa.text(f'CREATE SCHEMA "{schema}"'))
        conn.execute(sa.text(f'SET search_path TO "{schema}"'))
        conn.execute(
            sa.text(
                "CREATE TABLE connector_configs (id uuid PRIMARY KEY, project_id uuid NOT NULL, "
                "connector_type varchar(64) NOT NULL, status varchar(32) NOT NULL, "
                "last_error_kind varchar(64), consecutive_failures integer NOT NULL DEFAULT 0)"
            )
        )
        conn.execute(
            sa.text(
                "CREATE TABLE ingestion_jobs (id uuid PRIMARY KEY, connector_id uuid, "
                "job_type varchar(64) NOT NULL, error_message text, "
                "created_at timestamptz NOT NULL)"
            )
        )
        conn.commit()
        try:
            yield conn
        finally:
            conn.rollback()
            conn.execute(sa.text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
            conn.commit()


PROVIDER_REFUSAL = "Connector sync failed: folder_not_found -- API returned HTTP 404"
POLICY_DENIAL = (
    "Connector sync failed: permission_drift -- "
    "403: This connection access is disabled by organization policy."
)


def _connector(
    conn: sa.Connection,
    connector_type: str,
    status: str,
    kind: str | None,
    *last_syncs: str,
) -> uuid.UUID:
    """A connector whose sync jobs failed with ``last_syncs``, oldest first."""
    connector_id = uuid.uuid4()
    conn.execute(
        sa.text("INSERT INTO connector_configs VALUES (:id, :project, :type, :status, :kind, 3)"),
        {
            "id": connector_id,
            "project": uuid.uuid4(),
            "type": connector_type,
            "status": status,
            "kind": kind,
        },
    )
    for minutes, message in enumerate(last_syncs or (PROVIDER_REFUSAL,)):
        conn.execute(
            sa.text(
                "INSERT INTO ingestion_jobs VALUES (:id, :connector, 'connector_sync', :message, "
                "TIMESTAMPTZ '2026-11-20 12:00Z' + make_interval(mins => :minutes))"
            ),
            {
                "id": uuid.uuid4(),
                "connector": connector_id,
                "message": message,
                "minutes": minutes,
            },
        )
    return connector_id


def _state(conn: sa.Connection, connector_id: uuid.UUID) -> tuple:
    return tuple(
        conn.execute(
            sa.text(
                "SELECT status, last_error_kind, consecutive_failures "
                "FROM connector_configs WHERE id = :id"
            ),
            {"id": connector_id},
        ).one()
    )


def test_resumes_only_connections_a_refused_item_stopped(connection: sa.Connection) -> None:
    asana_gone = _connector(connection, "asana", "error", "folder_not_found")
    slack_unshared = _connector(connection, "slack", "error", "permission_drift")
    table_dropped = _connector(connection, "postgres_readonly", "error", "schema_mismatch")
    asana_signed_out = _connector(connection, "asana", "error", "auth_revoked")
    s3_folder_gone = _connector(connection, "s3", "error", "folder_not_found")
    gmail_bad_config = _connector(connection, "gmail", "error", "schema_mismatch")
    already_active = _connector(connection, "jira", "active", "permission_drift")
    refused_after_policy = _connector(
        connection, "slack", "error", "permission_drift", POLICY_DENIAL, PROVIDER_REFUSAL
    )

    resumed = MIGRATION.resume_item_stopped_connectors(connection)

    resumed_ids = {asana_gone, slack_unshared, table_dropped, refused_after_policy}
    assert {row[0] for row in resumed} == resumed_ids
    for connector_id in resumed_ids:
        assert _state(connection, connector_id) == ("active", None, 0)
    assert _state(connection, asana_signed_out) == ("error", "auth_revoked", 3)
    assert _state(connection, s3_folder_gone) == ("error", "folder_not_found", 3)
    assert _state(connection, gmail_bad_config) == ("error", "schema_mismatch", 3)
    assert _state(connection, already_active) == ("active", "permission_drift", 3)


def test_a_connection_lodge_access_rules_stopped_stays_stopped(
    connection: sa.Connection,
) -> None:
    denied = _connector(
        connection, "google_drive", "error", "permission_drift", PROVIDER_REFUSAL, POLICY_DENIAL
    )
    never_synced = _connector(connection, "slack", "error", "permission_drift")
    connection.execute(
        sa.text("DELETE FROM ingestion_jobs WHERE connector_id = :id"), {"id": never_synced}
    )

    assert MIGRATION.resume_item_stopped_connectors(connection) == []
    assert _state(connection, denied) == ("error", "permission_drift", 3)
    assert _state(connection, never_synced) == ("error", "permission_drift", 3)


def test_running_it_again_changes_nothing(connection: sa.Connection) -> None:
    _connector(connection, "google_drive", "error", "folder_not_found")

    assert len(MIGRATION.resume_item_stopped_connectors(connection)) == 1
    assert MIGRATION.resume_item_stopped_connectors(connection) == []
