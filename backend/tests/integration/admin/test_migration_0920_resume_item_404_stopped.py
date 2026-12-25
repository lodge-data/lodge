"""Migration 0920 resumes connections an item's HTTP 404 stopped as a schema mismatch."""

from __future__ import annotations

import importlib
import uuid
from collections.abc import Iterator

import pytest
import sqlalchemy as sa
from sqlalchemy.engine import Engine

pytestmark = pytest.mark.integration

MIGRATION = importlib.import_module("backend.migrations.versions.0920_resume_item_404_stopped")

# The exact stored form of a stopped connection's error.
ITEM_404 = "Connector sync failed: schema_mismatch -- API returned HTTP 404"
BAD_ID_400 = "Connector sync failed: schema_mismatch -- API returned HTTP 400"
SIGNED_OUT_401 = "Connector sync failed: auth_revoked -- API returned HTTP 401"


@pytest.fixture
def connection(owner_engine: Engine) -> Iterator[sa.Connection]:
    """A scratch schema holding only the columns the migration reads."""
    schema = f"resume_0920_{uuid.uuid4().hex}"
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


def _connector(
    conn: sa.Connection, connector_type: str, kind: str, *syncs: str | None
) -> uuid.UUID:
    """A stopped connector whose sync jobs ended with ``syncs``, oldest first."""
    connector_id = uuid.uuid4()
    conn.execute(
        sa.text("INSERT INTO connector_configs VALUES (:id, :project, :type, 'error', :kind, 1)"),
        {"id": connector_id, "project": uuid.uuid4(), "type": connector_type, "kind": kind},
    )
    for minutes, message in enumerate(syncs):
        conn.execute(
            sa.text(
                "INSERT INTO ingestion_jobs VALUES (:id, :connector, 'connector_sync', :message, "
                "TIMESTAMPTZ '2026-11-18 00:00Z' + make_interval(mins => :minutes))"
            ),
            {"id": uuid.uuid4(), "connector": connector_id, "message": message, "minutes": minutes},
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


def test_resumes_only_connections_an_item_refusal_stopped(connection: sa.Connection) -> None:
    asana_404 = _connector(connection, "asana", "schema_mismatch", None, None, ITEM_404)
    jira_404 = _connector(connection, "jira", "schema_mismatch", ITEM_404)
    slack_403 = _connector(connection, "slack", "schema_mismatch", ITEM_404[:-1] + "3")
    asana_400 = _connector(connection, "asana", "schema_mismatch", None, BAD_ID_400)
    asana_signed_out = _connector(connection, "asana", "auth_revoked", SIGNED_OUT_401)
    other_type_404 = _connector(connection, "epicor", "schema_mismatch", ITEM_404)
    older_404_newer_400 = _connector(connection, "asana", "schema_mismatch", ITEM_404, BAD_ID_400)
    no_sync = _connector(connection, "slack", "schema_mismatch")
    # Stopped since by a connection test; its last sync was a 404 of another kind.
    test_stopped = _connector(
        connection,
        "jira",
        "schema_mismatch",
        "Connector sync failed: folder_not_found -- API returned HTTP 404",
    )

    resumed = MIGRATION.resume_item_404_stopped_connectors(connection)

    assert {row[0] for row in resumed} == {asana_404, jira_404, slack_403}
    for connector_id in (asana_404, jira_404, slack_403):
        assert _state(connection, connector_id) == ("active", None, 0)
    for stopped in (asana_400, other_type_404, older_404_newer_400, no_sync, test_stopped):
        assert _state(connection, stopped) == ("error", "schema_mismatch", 1)
    assert _state(connection, asana_signed_out) == ("error", "auth_revoked", 1)


def test_running_it_again_changes_nothing(connection: sa.Connection) -> None:
    _connector(connection, "slack", "schema_mismatch", ITEM_404)

    assert len(MIGRATION.resume_item_404_stopped_connectors(connection)) == 1
    assert MIGRATION.resume_item_404_stopped_connectors(connection) == []
